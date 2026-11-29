"""Does a grounded claim actually say the thing? Citation and quote checks prove a claim is
*supported*; they pass a reply such as "The time limit to report a damaged item. [1]",
which communicates nothing.

These are domain-neutral lexical rules. They run outside any model, in every path that
turns evidence into text (agents, single-agent baseline, operator copilot). They catch
dropped numbers, conditions, negations and required steps. They do NOT judge meaning: a
fluent claim that answers a different question is still the verifier's job.
"""

import re
from collections.abc import Sequence

from app.modules.agents.contracts import Claim
from app.modules.agents.rules import content_words, normalise

# Words that name a kind of fact without stating it.
_LABEL_WORDS = content_words(
    "time limit window period policy rule rules information info detail details deadline fee "
    "cost price amount process procedure requirement requirements step steps condition "
    "conditions section answer question about regarding following explains describes covers "
    "how long much many"
)
_FILLER = content_words("please need want know tell me item items thing")
_NUMBER_WORDS = (
    "one two three four five six seven eight nine ten eleven twelve fourteen fifteen twenty "
    "thirty forty fifty sixty ninety hundred thousand"
).split()
_ZERO_ANSWERS = r"free|no|none|never|immediately|unlimited|any time|anytime|lifetime|nothing"
_QUANTITY = re.compile(
    rf"\d|\b({'|'.join(_NUMBER_WORDS)})\b\s+\w*\s*(second|minute|hour|day|week|month|year|"
    rf"dollar|euro|percent|time)s?\b|\b({_ZERO_ANSWERS})\b",
    re.I,
)
_ASKS_QUANTITY = re.compile(
    r"\bhow (long|many|much)\b|\bdeadline\b|\btime (limit|frame)\b|\bhow soon\b", re.I
)
_ASSERTS = re.compile(r"\b(is|are|can|cannot|can't|may|must|will|won't|does|do|has|have)\b", re.I)
# (name, markers in the source, markers that keep the same meaning in the claim)
_QUALIFIERS: list[tuple[str, str, str]] = [
    ("condition", r"\bif\b", r"\b(if|when|whenever|provided|for|in case)\b"),
    ("exception", r"\b(unless|except|excluding)\b", r"\b(unless|except|excluding|other than)\b"),
    ("restriction", r"\bonly\b", r"\b(only|solely|just|must)\b"),
    ("requirement", r"\b(must|require[sd]?|include|attach|provide)\b",
     r"\b(must|require[sd]?|include|including|attach|provide|need(s|ed)?|have to|has to|with)\b"),
    ("negation", r"\b(no|not|never|cannot|can't|won't)\b|n't\b",
     r"\b(no|not|never|cannot|can't|won't|without)\b|n't\b"),
]  # fmt: skip


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3})", "", text)))


def sentences(text: str) -> list[str]:
    """Hard-wrapped lines (PDF, plain text) are joined; blank lines, list items and
    headings still separate."""
    blocks = re.split(r"\n\s*\n|\n(?=\s*(?:[-*•#|]|\d+[.)]\s))", text)
    found: list[str] = []
    for block in blocks:
        joined = re.sub(r"\s+", " ", block).strip()
        found += [s for s in re.split(r"(?<=[.?!])\s+(?=[\"'(]?[A-Z0-9$])", joined) if s]
    return found


def source_sentence(quote: str, passage: str) -> str:
    """The whole sentence (or sentences) of the passage that contain the quote."""
    parts = sentences(passage)
    wanted = normalise(quote)
    for size in (1, 2, 3):
        for start in range(len(parts) - size + 1):
            window = " ".join(parts[start : start + size])
            if wanted in normalise(window):
                return window.lstrip("-*•# ").strip()
    return quote.strip()


def is_label(text: str, question: str, section: str) -> bool:
    """True when the text only names the topic: it adds nothing to the question and the
    heading, and states no quantity."""
    if _QUANTITY.search(text):
        return False
    # A short statement may reuse every word of the question ("Gift cards can be
    # refunded."). A verb that asserts something is what separates it from a topic name.
    if _ASSERTS.search(text):
        return False
    words = content_words(text)
    if len(text.split()) <= 3 and words <= content_words(f"{section} {question}") | _LABEL_WORDS:
        return True
    return not words - content_words(question) - content_words(section) - _LABEL_WORDS - _FILLER


def missing_facts(text: str, source: str) -> list[str]:
    """What the source sentence states that the claim silently dropped."""
    claim, origin = normalise(text), normalise(source)
    missing = ["quantity"] if _numbers(source) - _numbers(text) else []
    missing += [
        name
        for name, in_source, kept in _QUALIFIERS
        if re.search(in_source, origin) and not re.search(kept, claim)
    ]
    return missing


def complete_claim(
    claim: Claim, passage: str, section: str, question: str
) -> tuple[Claim | None, list[str]]:
    """Returns (claim to use, what was wrong). An incomplete claim is repaired by quoting
    its whole source sentence: nothing is invented and no model is called. If even that
    sentence says nothing, the claim is dropped."""
    source = source_sentence(claim.quote, passage)
    problems = missing_facts(claim.text, source)
    if is_label(claim.text, question, section):
        problems.append("label_only")
    if not problems:
        return claim, []
    if len(source) > 400 or len(source.split()) < 3 or is_label(source, question, section):
        return None, problems
    return Claim(text=source, ref=claim.ref, quote=source), problems


def question_parts(question: str) -> list[str]:
    """Split "What is X, and how long is Y?" into its separate questions."""
    pieces = re.split(
        r"(?<=\?)\s+|,?\s+(?:and|also|and also|plus)\s+"
        r"(?=(?:how|what|when|where|which|who|can|could|do|does|is|are|will)\b)",
        question.strip(),
        flags=re.I,
    )
    parts = [p.strip(" ,.?") for p in pieces]
    return [p for p in parts if content_words(p)] or [question.strip()]


def _answers(part: str, text: str, section: str) -> bool:
    if _ASKS_QUANTITY.search(part) and not _QUANTITY.search(text):
        return False
    return True


def unanswered_parts(question: str, claims: Sequence[tuple[str, str]]) -> list[str]:
    """Parts of the question no claim answers. `claims` are (text, section) pairs.
    With one part, only the quantity rule applies (a paraphrased question may share no
    words with its answer). With several, a part also needs a claim on its topic."""
    parts = question_parts(question)
    if len(parts) == 1:
        if claims and not any(_answers(parts[0], t, s) for t, s in claims):
            return parts
        return [] if claims else parts
    topics = [content_words(p) - _LABEL_WORDS - _FILLER for p in parts]
    shared = set.intersection(*topics)
    missing = []
    for part, topic in zip(parts, topics, strict=True):
        wanted = (topic - shared) or topic
        if not any(
            # Only the most specific heading counts: a document title such as "Returns
            # Policy" would otherwise cover every question about returns.
            wanted & content_words(f"{text} {section.split(' > ')[-1]}")
            and _answers(part, text, section)
            for text, section in claims
        ):
            missing.append(part)
    return missing
