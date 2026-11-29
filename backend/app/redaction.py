"""Masking for text that is kept for debugging (evaluation diagnostics and reports).

Second line of defence only: callers first keep an explicit allow-list of fields, and this then
masks what free text may still contain. Patterns are deliberately broad; a masked policy number
is a smaller problem than a leaked email address or token.
"""

import re

_RULES: list[tuple[re.Pattern[str], str]] = [
    # Credentials first, so their pieces are not half-matched by later rules.
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"), "[token]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "[token]"),
    (re.compile(r"\b(?:gsk|sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"), "[key]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[key]"),
    (re.compile(r"\b[a-fA-F0-9]{32,}\b"), "[key]"),
    # Contact details.
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[email]"),
    (re.compile(r"(?<![\w-])(?:\d[ -]?){12,18}\d(?![\w-])"), "[number]"),  # card-like runs
    (
        re.compile(
            r"(?<![\w-])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)[\s.-]?)?\d{3,4}[\s.-]\d{3,4}"
            r"(?:[\s.-]\d{2,4})?(?![\w-])"
        ),
        "[phone]",
    ),
    # Commerce identifiers.
    (re.compile(r"\bSBX[A-Z0-9]{4,}\b"), "[tracking]"),
    (re.compile(r"\b[A-Z]{2,4}\d{6,}[A-Z]{0,4}\b"), "[tracking]"),
    (re.compile(r"(?<![\w-])#?[A-Z]{1,3}-\d{3,}(?![\w-])"), "[order]"),
]


def redact_text(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
