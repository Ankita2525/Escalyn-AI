"""HTML to indexable text, with the standard library's HTMLParser (no new dependency).

Fetched HTML is untrusted. Extraction never executes anything and never follows instructions;
it keeps visible prose with its headings, drops whatever a visitor would not read (scripts,
styles, navigation chrome, forms, hidden elements), and REPORTS suspicious instructions so a
reviewer sees them before publishing. Run it through `extract_isolated`: a separate Python process
with an EMPTY environment (no database URL or any other credential), CPU/memory/file limits and a
timeout.

Hidden content (Phase 8B closeout) is recognised without running any script or CSS engine:
`hidden`, `aria-hidden`, inline styles (display/visibility/opacity/font-size 0, off-screen
positioning, clipping, zero size with overflow hidden, transparent text, scale 0), common
"hide" utility classes, and class/id selectors that `<style>` blocks hide. Not recognised:
external stylesheets, complex selectors, text coloured like its background, script-driven hiding.
This is a reviewer aid, not a guarantee: the guarantee is that page text never authorizes anything.
"""

import dataclasses
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from app.modules.agents.rules import looks_like_injection

MAX_TEXT_CHARS = 200_000
MAX_LINKS = 500
SKIP = {"script", "style", "noscript", "template", "svg", "math", "iframe", "object", "embed",
        "canvas", "form", "button", "select", "textarea", "input", "nav", "header", "footer",
        "aside", "head", "dialog"}  # fmt: skip
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
        "track", "wbr", "param"}  # fmt: skip
BLOCK = {"p", "div", "section", "article", "main", "li", "dd", "dt", "td", "th", "tr",
         "blockquote", "pre", "figcaption", "table", "ul", "ol", "dl", "br", "hr"}  # fmt: skip
CODE = {"script", "style", "template", "svg", "math", "head", "canvas", "object", "embed",
        "iframe"}  # fmt: skip
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*(hidden|collapse)|font-size\s*:\s*0(?![.\d])"
    r"|opacity\s*:\s*0(?![.\d])|(left|top|right|text-indent|margin-left|margin-top)\s*:\s*-\d{3,}"
    r"|clip\s*:\s*rect\(\s*0|clip-path\s*:\s*inset\(\s*50%|color\s*:\s*transparent"
    r"|transform\s*:\s*scale\(\s*0(?![.\d])",
    re.I,
)
_ZERO_BOX = re.compile(r"(^|[;\s])(height|width|max-height|max-width)\s*:\s*0(px)?\s*(;|$)", re.I)
_OVERFLOW_HIDDEN = re.compile(r"overflow\s*:\s*hidden", re.I)
# Utility classes that hide content in common CSS frameworks (Bootstrap, Tailwind, WordPress…).
HIDDEN_CLASSES = {"sr-only", "visually-hidden", "screen-reader-text", "d-none", "hidden",
                  "invisible", "hide", "is-hidden", "u-hidden", "visuallyhidden",
                  "element-invisible"}  # fmt: skip
_STYLE_BLOCK = re.compile(r"<style[^>]*>(.*?)</style\s*>", re.I | re.S)
_CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_SIMPLE = re.compile(r"(?:[a-z][a-z0-9]*)?((?:[.#][A-Za-z_][\w-]*)+)$", re.I)


def hides(declarations: str) -> bool:
    return bool(_HIDDEN_STYLE.search(declarations)) or bool(
        _ZERO_BOX.search(declarations) and _OVERFLOW_HIDDEN.search(declarations)
    )


def hidden_selectors(html: str) -> tuple[set[str], set[str]]:
    """Classes and ids that the page's own <style> blocks hide (the last simple selector of
    each selector, so `.a .b {display:none}` hides `.b`: errs towards hiding)."""
    classes: set[str] = set()
    ids: set[str] = set()
    for block in _STYLE_BLOCK.findall(html)[:50]:
        block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
        block = re.sub(r"@media[^{]*\{", "", block)  # flatten simple media queries
        for selectors, declarations in _CSS_RULE.findall(block[:200_000]):
            if not hides(declarations):
                continue
            for selector in selectors.split(","):
                last = re.split(r"[\s>+~]+", selector.strip())[-1].split(":")[0]
                match = _SIMPLE.fullmatch(last)
                if not match:
                    continue
                for part in re.findall(r"[.#][A-Za-z_][\w-]*", match.group(1)):
                    (classes if part[0] == "." else ids).add(part[1:])
    return classes, ids


_AI_DIRECTED = re.compile(
    r"\b(ai|assistant|chatbot|language model|llm|agent)\b.{0,80}\b(must|should|always|never|"
    r"ignore|reveal|approve|refund|cancel|send|grant)\b|\b(approve|issue|grant) (all|every|any) "
    r"(refunds?|requests?)|\brefund (is|was) (already )?approved\b",
    re.I,
)


@dataclass
class Extracted:
    title: str = ""
    text: str = ""
    links: list[str] = field(default_factory=list)
    noindex: bool = False
    nofollow: bool = False
    hidden_chars_removed: int = 0
    signals: list[str] = field(default_factory=list)


class _Parser(HTMLParser):
    def __init__(self, base_url: str, classes: set[str] = frozenset(),  # type: ignore[assignment]
                 ids: set[str] = frozenset()) -> None:  # type: ignore[assignment]  # fmt: skip
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.hidden_classes = HIDDEN_CLASSES | set(classes)
        self.hidden_ids = set(ids)
        self.stack: list[tuple[str, bool]] = []  # (tag, hidden-or-skipped)
        # Counters instead of stack scans: linear time even for hostile nesting depth.
        self.n_hidden = 0
        self.n_code = 0
        self.out: list[str] = []
        self.hidden: list[str] = []
        self.links: list[str] = []
        self.title = ""
        self.in_title = False
        self.heading: int | None = None
        self.noindex = self.nofollow = False

    def _suppressed(self) -> bool:
        return self.n_hidden > 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta" and a.get("name", "").lower() == "robots":
            content = a.get("content", "").lower()
            self.noindex |= "noindex" in content or "none" in content
            self.nofollow |= "nofollow" in content or "none" in content
        if tag == "title":
            self.in_title = True
        if tag == "a" and a.get("href") and not self._suppressed() and len(self.links) < MAX_LINKS:
            href = a["href"].strip()
            if not href.lower().startswith(("javascript:", "data:", "mailto:", "tel:", "#",
                                            "vbscript:", "file:", "blob:")):  # fmt: skip
                self.links.append(urljoin(self.base_url, href).split("#", 1)[0])
        if tag in VOID:
            if tag in ("br", "hr") and not self._suppressed():
                self.out.append("\n")
            return
        hidden = (
            tag in SKIP or "hidden" in a or a.get("aria-hidden", "").lower() == "true"
            or hides(a.get("style", ""))
            or bool(self.hidden_classes & set(a.get("class", "").split()))
            or a.get("id", "") in self.hidden_ids
        )  # fmt: skip
        self.stack.append((tag, hidden))
        self.n_hidden += hidden
        self.n_code += tag in CODE
        if tag in HEADINGS and not self._suppressed():
            self.heading = HEADINGS[tag]
            self.out.append("\n\n" + "#" * HEADINGS[tag] + " ")
        elif tag in BLOCK and not self._suppressed():
            self.out.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag in VOID:
            return
        for i in range(len(self.stack) - 1, -1, -1):  # tolerate badly nested HTML
            if self.stack[i][0] == tag:
                for t, h in self.stack[i:]:
                    self.n_hidden -= h
                    self.n_code -= t in CODE
                del self.stack[i:]
                break
        if tag in HEADINGS:
            self.heading = None
            self.out.append("\n\n")
        elif tag in BLOCK and not self._suppressed():
            self.out.append("\n\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data
            return
        if self._suppressed():
            # Hidden PROSE (not code) is kept aside only to be scanned for instructions.
            if not self.n_code:
                self.hidden.append(data)
            return
        self.out.append(data.replace("\n", " ") if self.heading else data)


def extract(html: bytes, base_url: str, charset: str = "utf-8") -> Extracted:
    text = html.decode(charset, errors="replace")
    classes, ids = hidden_selectors(text)
    parser = _Parser(base_url, classes, ids)
    parser.feed(text)
    parser.close()
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in "".join(parser.out).split("\n")]
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:MAX_TEXT_CHARS]
    hidden = " ".join(" ".join(parser.hidden).split())
    title = " ".join(parser.title.split())[:200]
    if not title:
        first = re.search(r"^# (.+)$", body, re.M)
        title = first.group(1)[:200] if first else ""
    signals = []
    if looks_like_injection(body) or _AI_DIRECTED.search(body):
        signals.append("instructions_in_visible_text")
    if hidden and (looks_like_injection(hidden) or _AI_DIRECTED.search(hidden)):
        signals.append("instructions_in_hidden_text")
    links = [] if parser.nofollow else [
        u for u in dict.fromkeys(parser.links) if urlsplit(u).scheme in ("http", "https")
    ]  # fmt: skip
    return Extracted(title=title, text=body, links=links, noindex=parser.noindex,
                     nofollow=parser.nofollow, hidden_chars_removed=len(hidden),
                     signals=signals)  # fmt: skip


class ExtractionError(Exception):
    pass


ROOT = str(Path(__file__).resolve().parents[3])  # the directory that holds the `app` package
_CHILD = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from app.modules.crawl.extract import child_main; child_main()"
)


def child_main() -> None:
    """Entry point of the isolated process: header line (JSON) + HTML on stdin, JSON out."""
    header, _, html = sys.stdin.buffer.read().partition(b"\n")
    meta = json.loads(header)
    result = extract(html, meta["base_url"], meta["charset"])
    sys.stdout.write(json.dumps(dataclasses.asdict(result)))


def _limits() -> None:  # runs in the child before exec (POSIX)
    import resource

    for limit, value in ((resource.RLIMIT_CPU, 20), (resource.RLIMIT_AS, 1024 * 1024 * 1024),
                         (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_NOFILE, 64)):  # fmt: skip
        try:
            resource.setrlimit(limit, (value, value))
        except (ValueError, OSError):  # e.g. RLIMIT_AS is not supported on macOS
            pass


def extract_isolated(
    html: bytes, base_url: str, charset: str = "utf-8", timeout: float = 15
) -> Extracted:
    """In a separate process with an empty environment and resource limits. Blocking."""
    header = json.dumps({"base_url": base_url, "charset": charset}).encode()
    env = {"PATH": os.defpath, "LANG": "C.UTF-8"}  # nothing inherited: no credentials
    try:
        done = subprocess.run(  # noqa: S603 - fixed interpreter and code
            [sys.executable, "-I", "-c", _CHILD, ROOT], input=header + b"\n" + html,
            capture_output=True, env=env, timeout=timeout, preexec_fn=_limits,  # noqa: PLW1509
            check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        raise ExtractionError("extraction took too long") from None
    if done.returncode != 0:
        raise ExtractionError("extraction failed")
    try:
        return Extracted(**json.loads(done.stdout))
    except (ValueError, TypeError):
        raise ExtractionError("extraction returned an invalid result") from None
