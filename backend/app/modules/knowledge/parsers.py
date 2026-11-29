"""Deterministic text extraction: same bytes in, same blocks out. No LLM is involved."""

import csv
import io
import multiprocessing
import re
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from typing import Any

from pypdf import PdfReader

MAX_PDF_PAGES = 200
MAX_TEXT_CHARS = 1_000_000
MAX_CSV_ROWS = 5_000
MAX_CSV_FIELD = 20_000


class ParseError(ValueError):
    """The file itself is the problem. Retrying cannot help."""


@dataclass
class Block:
    """A run of text that belongs to one section. Chunks never cross block boundaries."""

    section_path: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[^\S\n]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line.strip() for line in text.split("\n"))).strip()


class _Sections:
    def __init__(self, metadata: dict[str, Any] | None = None) -> None:
        self.blocks: list[Block] = []
        self.stack: list[tuple[int, str]] = []
        self.lines: list[str] = []
        self.metadata = metadata or {}

    def flush(self) -> None:
        body = _clean("\n".join(self.lines))
        if body:
            path = " > ".join(title for _, title in self.stack)
            self.blocks.append(Block(path, body, dict(self.metadata)))
        self.lines = []

    def heading(self, level: int, title: str) -> None:
        self.flush()
        self.stack = [(lv, t) for lv, t in self.stack if lv < level]
        self.stack.append((level, title.strip()[:150]))


def parse_markdown(text: str) -> list[Block]:
    sections = _Sections()
    fence: str | None = None
    for line in text.split("\n"):
        marker = re.match(r"\s*(```|~~~)", line)
        if marker:
            fence = None if fence == marker[1] else (fence or marker[1])
        heading = None if fence else re.match(r"(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if heading and heading[2]:
            sections.heading(len(heading[1]), heading[2])
        else:
            sections.lines.append(line)
    sections.flush()
    return sections.blocks


def _is_caps_heading(line: str) -> bool:
    letters = [c for c in line if c.isalpha()]
    return (
        3 <= len(letters)
        and len(line) <= 80
        and all(c.isupper() for c in letters)
        and line[-1] not in ".,;!?"
    )


def parse_text(text: str) -> list[Block]:
    """Plain text has no markup, so only two unambiguous heading styles are recognised:
    ALL CAPS lines that stand alone, and lines underlined with === or ---."""
    sections = _Sections()
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    i = 0
    while i < len(lines):
        line = lines[i]
        following = lines[i + 1] if i + 1 < len(lines) else ""
        if line and re.fullmatch(r"={3,}|-{3,}", following):
            sections.heading(1 if following[0] == "=" else 2, line)
            i += 2
            continue
        if line and _is_caps_heading(line) and (i == 0 or not lines[i - 1]):
            sections.heading(1, line)
        else:
            sections.lines.append(line)
        i += 1
    sections.flush()
    return sections.blocks


def parse_pdf(data: bytes) -> list[Block]:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ParseError("Password-protected PDFs are not supported")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ParseError(f"PDF has more than {MAX_PDF_PAGES} pages")
        blocks: list[Block] = []
        total = 0
        for number, page in enumerate(reader.pages, start=1):
            raw = page.extract_text() or ""
            total += len(raw)
            if total > MAX_TEXT_CHARS:
                raise ParseError("PDF contains too much text")
            # Re-join words hyphenated across a line break.
            body = _clean(re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", raw))
            if body:
                blocks.append(Block(f"Page {number}", body, {"page": number}))
    except ParseError:
        raise
    except Exception as exc:  # pypdf raises many types on malformed input
        raise ParseError("The PDF is damaged or uses an unsupported feature") from exc
    if not blocks:
        raise ParseError("No extractable text. Scanned PDFs need OCR, which is not supported")
    return blocks


def parse_csv(text: str) -> list[Block]:
    """One block per row, so every citation points at exact rows. Rows with question/answer
    columns are treated as FAQ entries."""
    csv.field_size_limit(MAX_CSV_FIELD)
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except csv.Error as exc:
        raise ParseError(f"Invalid CSV: {exc}") from exc
    if len(rows) < 2:
        raise ParseError("CSV needs a header row and at least one data row")
    if len(rows) - 1 > MAX_CSV_ROWS:
        raise ParseError(f"CSV has more than {MAX_CSV_ROWS} rows")
    header = [h.strip() for h in rows[0]]
    if not all(header) or len({h.lower() for h in header}) != len(header):
        raise ParseError("CSV header names must be non-empty and unique")
    lower = [h.lower() for h in header]
    faq = "question" in lower and "answer" in lower
    blocks: list[Block] = []
    for number, row in enumerate(rows[1:], start=2):  # 1-based file row, header is row 1
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != len(header):
            raise ParseError(f"CSV row {number} has {len(row)} fields, expected {len(header)}")
        record = {name: _clean(cell) for name, cell in zip(lower, row, strict=True)}
        if faq:
            question, answer = record["question"], record["answer"]
            if not question or not answer:
                raise ParseError(f"CSV row {number} is missing a question or an answer")
            extra = [
                f"{h}: {record[h.lower()]}"
                for h in header
                if h.lower() not in ("question", "answer") and record[h.lower()]
            ]
            body = "\n".join([f"Q: {question}", f"A: {answer}", *extra])
            blocks.append(Block(question[:150], body, {"row": number, "faq": True}))
        else:
            body = "\n".join(f"{h}: {record[h.lower()]}" for h in header if record[h.lower()])
            blocks.append(Block(f"Row {number}", body, {"row": number}))
    return blocks


def parse(source_type: str, data: bytes) -> list[Block]:
    if source_type == "pdf":
        return parse_pdf(data)
    text = data.decode("utf-8-sig")
    if len(text) > MAX_TEXT_CHARS:
        raise ParseError("The file contains too much text")
    # "web": text already extracted from HTML by the crawl runner, as Markdown-style headings.
    parsers = {"md": parse_markdown, "txt": parse_text, "csv": parse_csv, "web": parse_markdown}
    blocks = parsers[source_type](text)
    if not blocks:
        raise ParseError("No extractable text")
    return blocks


def _child(pipe: Connection, source_type: str, data: bytes) -> None:
    try:
        pipe.send(("ok", parse(source_type, data)))
    except ParseError as exc:
        pipe.send(("error", str(exc)))
    except BaseException as exc:  # report, never hang the parent
        pipe.send(("error", f"Parser failed ({type(exc).__name__})"))


def parse_isolated(source_type: str, data: bytes, timeout: float) -> list[Block]:
    """Parse in a child process, so a hostile file that loops or crashes the parser can be
    killed without taking down the worker. Blocking: call it from a thread."""
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(send, source_type, data), daemon=True)
    process.start()
    send.close()
    try:
        if not receive.poll(timeout):
            raise ParseError("Parsing took too long")
        try:
            status, payload = receive.recv()
        except EOFError:
            raise ParseError("The parser crashed on this file") from None
    finally:
        if process.is_alive():
            process.kill()
        process.join()
    if status != "ok":
        raise ParseError(payload)
    result: list[Block] = payload
    return result
