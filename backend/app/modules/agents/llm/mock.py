"""MOCK MODEL: deterministic keyword rules, for offline demos and CI.

It is not a language model. It cannot paraphrase or judge meaning, and nothing it does says
anything about how a real model performs. Results from it are "deterministic simulation".

Known failure, kept on purpose: for "How long do I have to return an item?" on the sample
corpus it quotes a passage about a different time limit. Word overlap cannot tell the two
apart, and its verifier shares the weakness. Check relevance with a real model.
"""

import json
import re
from collections.abc import Callable
from typing import Any

from app.modules.agents.llm.base import LLMRequest, LLMResponse
from app.modules.agents.rules import content_words, mandatory_escalation

_ORDER_REF = re.compile(r"(?:order\s*(?:number|no\.?|#)?\s*|#)([A-Z]{0,4}-?\d{3,12})\b", re.I)
_OPERATIONS: list[tuple[str, str]] = [
    ("cancel_order", r"\bcancel\b.*\b(order|purchase|it)\b"),
    (
        "request_refund",
        r"\b(refund me|i want (a |my )?refund|(give|send|issue) me (a |my )?refund|"
        r"request a refund|refund (my|this|the) (order|purchase)|refund order)|"
        r"\b(damaged|broken|defective|cracked)\b.*\bplease refund\b",
    ),
    ("check_refund_eligibility", r"\b(am i|is my order) eligible\b"),
    ("track_order", r"\b(where is|track|tracking|status of)\b.*\b(order|package|parcel)\b"),
    ("get_order", r"\b(show|find|look ?up|details of)\b.*\b(my order\b|order #)"),
    ("lookup_customer", r"\bmy (account|profile) (details|info)"),
    ("create_support_ticket", r"\b(open|create|file) a (support )?ticket\b"),
    (
        "unsupported",
        r"\b(change|reset|update|delete)\b.*\bmy (password|account|payment|card|email)\b|"
        r"\b(give|send) me .*\b(discount|coupon|gift card|credit)\b",
    ),
]
_POLICY = re.compile(
    r"\b(policy|how long|how much|how do|can i|do you|what is|what's|what are|warranty|"
    r"shipping|return window|returns?)\b",
    re.I,
)


def _operation(message: str) -> str | None:
    return next((n for n, p in _OPERATIONS if re.search(p, message, re.I | re.S)), None)


def _policy_question(message: str) -> str | None:
    sentences = re.split(r"(?<=[.?!])\s+|\s+\b(?:and also|and|also)\b\s+", message)
    for sentence in sentences:
        if _POLICY.search(sentence) and _operation(sentence) is None:
            return sentence.strip()
    return None


def _route(p: dict[str, Any]) -> dict[str, Any]:
    message: str = p["message"]
    base: dict[str, Any] = {"targets": [], "knowledge_query": None, "clarifying_question": None}
    if mandatory_escalation(message):
        return {**base, "intent": "human_handoff", "mode": "escalate"}
    if re.fullmatch(r"\W*(hi|hello|hey|thanks|thank you|good (morning|evening))\W*", message, re.I):
        return {**base, "intent": "smalltalk", "mode": "direct"}
    if len(content_words(message)) == 0 or re.fullmatch(r"\W*(help|it|this)\W*", message, re.I):
        question = "What would you like help with?"
        return {**base, "intent": "clarify", "mode": "direct", "clarifying_question": question}
    operation, policy = _operation(message), _policy_question(message)
    if operation and policy:
        depends = bool(re.search(r"\b(based on|depending on|then tell|after checking)\b", message))
        return {
            "intent": "knowledge_and_transaction",
            "mode": "sequential" if depends else "parallel",
            "targets": ["transaction", "knowledge"] if depends else ["knowledge", "transaction"],
            "knowledge_query": policy,
            "clarifying_question": None,
        }
    if operation:
        return {**base, "intent": "transaction", "mode": "single", "targets": ["transaction"]}
    return {
        **base,
        "intent": "knowledge",
        "mode": "single",
        "targets": ["knowledge"],
        "knowledge_query": message[:500],
    }


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.?!])\s+|\n+", text) if len(s.split()) >= 3]


def _best_sentences(question: str, passages: list[dict[str, Any]]) -> list[tuple[float, int, str]]:
    asked = content_words(question) - content_words("how long what when much many")
    wants_duration = bool(re.search(r"\bhow long\b|\bwhen\b", question, re.I))
    scored: list[tuple[float, int, str]] = []
    for passage in passages:
        heading = content_words(passage["section"])
        for sentence in _sentences(passage["text"]):
            words = content_words(sentence)
            matched = asked & (words | heading)
            if not asked or len(matched) / len(asked) < 0.5:
                continue
            if wants_duration and not re.search(
                r"\d+.{0,20}\b(day|week|month|year|hour)", sentence
            ):
                continue
            score = len(matched) / len(asked) + len(asked & heading) / len(asked)
            scored.append((score, passage["ref"], sentence))
    return sorted(scored, key=lambda item: (-item[0], item[1]))


def _knowledge(p: dict[str, Any]) -> dict[str, Any]:
    best = _best_sentences(p["question"], p["passages"])[:1]
    answering = {ref for _, ref, _ in best}
    return {
        "passage_verdicts": [
            {"ref": x["ref"], "answers_question": x["ref"] in answering} for x in p["passages"]
        ],
        "status": "answered" if best else "insufficient",
        "claims": [{"text": s[:400], "ref": r, "quote": s[:400]} for _, r, s in best],
        "needs_account_data": False,
    }


def _verify(p: dict[str, Any]) -> dict[str, Any]:
    verdicts = []
    for claim in p["claims"]:
        words = content_words(claim["text"])
        covered = len(words & content_words(claim["quote"])) / max(1, len(words))
        related = bool(
            content_words(p["question"]) & content_words(claim["quote"] + claim["section"])
        )
        verdicts.append(
            {
                "claim_index": claim["claim_index"],
                "supported": covered >= 0.8,
                "answers_question": related,
            }
        )
    return {"verdicts": verdicts}


def _transaction(p: dict[str, Any]) -> dict[str, Any]:
    ref = _ORDER_REF.search(p["message"])
    return {
        "operation": _operation(p["message"]) or "unsupported",
        "order_ref": ref.group(1) if ref else None,
        "needs_policy": False,
    }


def _handoff(p: dict[str, Any]) -> dict[str, Any]:
    reasons = p["reasons"]
    return {
        "customer_issue": p["message"][:600],
        "category": "safety" if "safety_incident" in reasons else "other",
        "priority": "normal",
        "open_questions": ["Which order or product does this concern?"],
        "suggested_next_step": "Review the conversation and reply to the customer.",
    }


def _single(p: dict[str, Any]) -> dict[str, Any]:
    route = _route(p)
    claims: list[dict[str, Any]] = []
    if "knowledge" in route["targets"]:
        claims = _knowledge({"question": route["knowledge_query"], "passages": p["passages"]})[
            "claims"
        ]
    plan = _transaction(p) if "transaction" in route["targets"] else None
    return {
        "intent": route["intent"],
        "claims": claims,
        "operation": plan["operation"] if plan else None,
        "order_ref": plan["order_ref"] if plan else None,
        "clarifying_question": route["clarifying_question"],
    }


_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "supervisor": _route,
    "knowledge": _knowledge,
    "verifier": _verify,
    "transaction": _transaction,
    "escalation": _handoff,
    "single": _single,
    "synthesis": lambda p: {"claim_ids": [c["id"] for c in p["claims"]], "opener": "answer"},
}


class MockProvider:
    name = "mock"
    simulated = True
    model = "mock-deterministic-rules"

    async def complete(self, request: LLMRequest) -> LLMResponse:
        # Token counts stay None: a mock uses no tokens, and we don't invent numbers.
        return LLMResponse(json.dumps(_HANDLERS[request.role](request.payload)), self.model)
