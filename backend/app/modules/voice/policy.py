"""Which messages may be read aloud, and what text is spoken. Enforced by the API: the
widget's Listen button is only a hint (`speakable` in the message list)."""

import re

from app.models import Message

MAX_SPOKEN_CHARS = 600
SPEAKABLE_ROLES = {"ai", "operator"}  # assistant replies and support-agent replies
# Content that must never be spoken, even if it reached a message: one-time codes, email
# addresses, card-like or account-like digit runs, credentials and payment wording.
_NEVER_SPOKEN = [
    re.compile(r"(?<![\w-])\d{6}(?![\w-])"),  # a verification-code-shaped number
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    re.compile(r"(?:\d[ -]?){12,19}"),  # card or account numbers
    re.compile(
        r"\b(password|passcode|one-time code|verification code|security code|cvv|cvc|"
        r"pin code|iban|sort code|routing number|card number)\b",
        re.I,
    ),  # fmt: skip
]


def speakable(message: Message) -> bool:
    if message.role not in SPEAKABLE_ROLES or message.sensitive:  # sensitive = account data
        return False
    if message.action_event is not None:  # action results: amounts, refunds, order changes
        return False
    return not any(p.search(message.content) for p in _NEVER_SPOKEN)


def spoken_text(content: str) -> str:
    """What the voice says: no citation markers, sandbox labels or markup; long replies are
    cut at a sentence boundary (the full text stays on screen)."""
    text = re.sub(r"\s*\[\d+\]", "", content)
    text = re.sub(r"\[SANDBOX\]\s*", "", text)
    text = re.sub(r"[*_`#>|]+", " ", text)
    text = " ".join(text.split())
    if len(text) <= MAX_SPOKEN_CHARS:
        return text
    cut = text[:MAX_SPOKEN_CHARS]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return (cut[: end + 1] if end > 100 else cut.rsplit(" ", 1)[0]) + " The rest is on screen."
