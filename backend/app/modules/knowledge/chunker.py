"""Section-aware chunking with overlap. Pure and deterministic."""

import re
from dataclasses import dataclass
from typing import Any

from app.modules.knowledge.parsers import Block, ParseError

# bge-small reads at most 512 word-pieces. These estimates leave headroom for the heading
# that is prepended before embedding, and for words that split into several pieces.
MAX_TOKENS = 220
OVERLAP_TOKENS = 40
MAX_CHARS = 1500
MAX_CHUNKS = 2_000


@dataclass(frozen=True)
class ChunkDraft:
    ordinal: int
    section_path: str
    content: str
    token_count: int
    metadata: dict[str, Any]


def count_tokens(text: str) -> int:
    """Estimate: words plus punctuation marks. Model-independent on purpose."""
    return len(re.findall(r"\w+|[^\w\s]", text))


def _fits(text: str, max_tokens: int) -> bool:
    return len(text) <= MAX_CHARS and count_tokens(text) <= max_tokens


def _units(text: str, max_tokens: int) -> list[str]:
    """Break text at the most natural boundary that fits: paragraph, line/sentence, word,
    and only for pathological input, characters."""
    units: list[str] = []
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if _fits(paragraph, max_tokens):
            units.append(paragraph)
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|\n", paragraph):
            if _fits(sentence, max_tokens):
                if sentence.strip():
                    units.append(sentence.strip())
                continue
            current = ""
            for word in sentence.split():
                pieces = [word]
                if not _fits(word, max_tokens):
                    step = min(MAX_CHARS, max_tokens)
                    pieces = [word[i : i + step] for i in range(0, len(word), step)]
                for piece in pieces:
                    candidate = f"{current} {piece}".strip()
                    if current and not _fits(candidate, max_tokens):
                        units.append(current)
                        current = piece
                    else:
                        current = candidate
            if current:
                units.append(current)
    return units


def _tail(units: list[str], budget: int) -> list[str]:
    """The overlap carried into the next chunk: whole trailing units, or, if the last unit is
    too big, its trailing words."""
    tail: list[str] = []
    used = 0
    for unit in reversed(units):
        size = count_tokens(unit)
        if used + size > budget:
            break
        tail.insert(0, unit)
        used += size
    if tail or not units:
        return tail
    words: list[str] = []
    for word in reversed(units[-1].split()):
        if count_tokens(" ".join([word, *words])) > budget:
            break
        words.insert(0, word)
    return [" ".join(words)] if words else []


def chunk_blocks(
    blocks: list[Block], max_tokens: int = MAX_TOKENS, overlap: int = OVERLAP_TOKENS
) -> list[ChunkDraft]:
    if not 0 <= overlap < max_tokens:
        raise ValueError("overlap must be smaller than max_tokens")
    chunks: list[ChunkDraft] = []

    def emit(block: Block, units: list[str]) -> None:
        content = "\n".join(units)
        chunks.append(
            ChunkDraft(
                len(chunks), block.section_path, content, count_tokens(content), block.metadata
            )
        )
        if len(chunks) > MAX_CHUNKS:
            raise ParseError(f"Document produces more than {MAX_CHUNKS} chunks")

    for block in blocks:
        current: list[str] = []
        for unit in _units(block.text, max_tokens):
            if current and not _fits("\n".join([*current, unit]), max_tokens):
                emit(block, current)
                current = _tail(current, overlap)
                if current and not _fits("\n".join([*current, unit]), max_tokens):
                    current = []
            current.append(unit)
        if current:
            emit(block, current)
    return chunks
