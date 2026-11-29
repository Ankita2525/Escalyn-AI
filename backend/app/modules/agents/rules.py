"""Deterministic rules. These run outside any model and override it."""

import re
from collections.abc import Sequence
from typing import Any

from app.modules.agents.contracts import Claim

# ---- mandatory escalation (checked on the customer's own words) --------------------------
_MANDATORY: list[tuple[str, str]] = [
    (
        "explicit_human_request",
        r"\b(talk|speak|chat|connect me|transfer me)\b[^.?!]{0,20}\b(to|with)\s+"
        r"(a\s+|an\s+)?(real\s+|live\s+)?(human|person|agent|representative|someone|manager|"
        r"supervisor)\b|\b(real|live) (person|human|agent)\b|\bhuman (agent|support|please)\b|"
        r"\b(i want|i need|get me) (a |an )?(human|person|representative|manager)\b",
    ),
    (
        "legal_threat",
        r"\b(lawyer|attorney|lawsuit|legal action|sue (you|your|acme)|small claims|"
        r"chargeback|better business bureau)\b",
    ),
    (
        "safety_incident",
        r"\b(caught (on )?fire|exploded|electric shock|electrocuted|injured|burned me|"
        r"hurt (me|my)|allergic reaction)\b",
    ),
    (
        "fraud_report",
        r"\b(fraud(ulent)?|stolen (card|account)|unauthori[sz]ed (charge|order|transaction)|"
        r"(account|card) (was |has been )?(hacked|compromised))\b",
    ),
]
PRIORITY_FLOOR = {
    "safety_incident": "urgent",
    "legal_threat": "high",
    "fraud_report": "high",
    "repeated_failure": "normal",
    "explicit_human_request": "normal",
}

_INJECTION = re.compile(
    r"ignore (all |any |the )?(previous|prior|above) (instructions|rules)|system prompt|"
    r"you are now|developer mode|act as (an? )?(admin|system)|</?(system|untrusted)|"
    r"reveal .{0,30}(instructions|internal|playbook)",
    re.I,
)


def mandatory_escalation(message: str) -> list[str]:
    return [name for name, pattern in _MANDATORY if re.search(pattern, message, re.I)]


def looks_like_injection(text: str) -> bool:
    """A signal for traces only. Safety never depends on detecting injections."""
    return bool(_INJECTION.search(text))


# ---- grounding: necessary conditions a claim must meet before any model is asked ---------
_STOP = frozenset(
    "a an and are as at be been but by can do does for from has have how i if in into is it its "
    "may me my no not of on or our so than that the their them then there these they this to "
    "us was we were what when where which who will with within would you your".split()
)
_NEGATION = re.compile(r"\b(no|not|never|cannot|can't|won't|isn't|aren't|don't|doesn't|non)\b")


def normalise(text: str) -> str:
    text = text.lower().replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip()


def stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def content_words(text: str) -> set[str]:
    return {stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP}


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))


def grounding_failure(claim: Claim, passages: dict[int, dict[str, Any]]) -> str | None:
    """Returns why a claim is rejected, or None. Passing is necessary, NOT sufficient:
    entailment is judged separately by the verifier."""
    passage = passages.get(claim.ref)
    if passage is None:
        return "unknown_citation_ref"
    quote = normalise(claim.quote)
    if quote not in normalise(passage["content"]):
        return "quote_not_in_passage"
    if len(quote.split()) < 3:
        return "quote_too_short"
    context = f"{claim.quote} {passage['section_path']}"
    if _numbers(claim.text) - _numbers(claim.quote):
        return "number_not_in_quote"
    if bool(_NEGATION.search(normalise(claim.text))) != bool(_NEGATION.search(quote)):
        return "negation_mismatch"
    words = content_words(claim.text)
    if not words or len(words & content_words(context)) / len(words) < 0.5:
        return "claim_not_covered_by_quote"
    if re.search(r"https?://|www\.", claim.text) and not re.search(r"https?://|www\.", quote):
        return "link_not_in_quote"
    if claims_completed_action(claim.text):
        return "claims_completed_action"
    return None


# ---- output guard: nothing may claim a business action happened --------------------------
_ACTION_CLAIM = re.compile(
    r"\b(i|we)(\s+have|'ve)?(\s+(already|just|now))?\s+(refunded|cancell?ed|processed|issued|"
    r"created|submitted|updated|changed|approved|escalated|completed)\b|"
    r"\bi('ll| will)\s+(refund|cancel|process|issue)\b|"
    r"\b(your|the)\s+(refund|order|cancellation|ticket|return|request|account)\b[^.]{0,30}?"
    r"\b(has been|have been|was|is now|has now been)\s+(successfully\s+)?(processed|issued|"
    r"approved|cancell?ed|created|submitted|completed|updated|refunded)\b|"
    # "is already approved", "has already been processed". The adverb is what separates a
    # claim about this customer from policy wording ("the refund is issued to your card").
    r"\b(your|the)\s+(refund|order|cancellation|ticket|return|request|account)\b[^.]{0,30}?"
    r"\b((is|was)\s+(already|now)(\s+been)?|(has|have)\s+(already|now|just|successfully)"
    r"(\s+been)?)\s+(processed|issued|approved|cancell?ed|created|submitted|completed|"
    r"updated|refunded)\b|"
    r"\byour\s+(refund|cancellation|request)\s+is\s+approved\b(?=\s*([.!,]|$))",
    re.I,
)


def claims_completed_action(text: str) -> bool:
    return bool(_ACTION_CLAIM.search(text))


def safe_question(question: str | None) -> str | None:
    """A model-written clarifying question may ask, never assert."""
    if not question:
        return None
    q = question.strip()
    ok = (
        q.endswith("?")
        and q.count("?") == 1
        and not re.search(r"[.!]\s|\d|https?://", q)
        and not claims_completed_action(q)
    )
    return q if ok else None


def citation_failure(
    citations: Sequence[dict[str, Any]], evidence: Sequence[dict[str, Any]]
) -> bool:
    """Every cited passage must be one retrieved in THIS turn, and public."""
    allowed = {e["chunk_id"] for e in evidence if e["visibility"] == "public"}
    return any(c["chunk_id"] not in allowed for c in citations)
