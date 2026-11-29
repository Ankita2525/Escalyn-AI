"""Supervisor: intent detection and routing (one model call), dynamic delegation
(deterministic scheduling over the plan) and response synthesis (selection of verified
claims; facts and notices are assembled by code)."""

import hashlib
import re
from typing import Any

from app.modules.agents.budget import BudgetExceeded
from app.modules.agents.contracts import Claim, RoutingDecision, SynthesisPlan
from app.modules.agents.deps import TurnDeps
from app.modules.agents.llm.base import LLMError
from app.modules.agents.rules import safe_question
from app.modules.agents.specialists import EXPECTED, failure_reason, gaps
from app.modules.agents.state import TurnState
from app.modules.agents.structured import call_structured

FAILED_OUTCOMES = {"abstained", "unavailable"}


def signature(task: dict[str, Any]) -> str:
    raw = f"{task['agent']}|{' '.join(task.get('query', '').lower().split())}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def plan_queue(decision: RoutingDecision, message: str) -> list[dict[str, Any]]:
    return [
        {
            "agent": agent,
            "query": (decision.knowledge_query or message) if agent == "knowledge" else message,
        }
        for agent in decision.targets
    ]


def _prior(results: dict[str, Any]) -> dict[str, Any]:
    """What a later agent in a sequence is told: statuses and claims, not raw documents."""
    prior: dict[str, Any] = {}
    if k := results.get("knowledge"):
        prior["knowledge"] = {"status": k["status"], "claims": [c["text"] for c in k["claims"]]}
    if t := results.get("transaction"):
        prior["transaction"] = {"operation": t["operation"], "status": t["status"]}
    return prior


def schedule(
    queue: list[dict[str, Any]], results: dict[str, Any], message: str, parallel: bool
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Pick the next dispatch. An agent may ask for a colleague (`follow_up`); that adds one
    task, and an agent that already ran is never asked again."""
    queue = list(queue)
    planned = {t["agent"] for t in queue} | set(results)
    for result in list(results.values()):
        wanted = result.get("follow_up")
        if wanted and wanted not in planned:
            query = result.get("follow_up_query")
            task = {"agent": wanted, "query": query or message, "delegated": True}
            if query:  # explains an action already decided by the policy engine
                task["advisory"] = True
            queue.append(task)
            planned.add(wanted)
    count = len(queue) if parallel else 1
    return [{**t, "prior": _prior(results)} for t in queue[:count]], queue[count:]


async def supervisor(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    try:
        update: dict[str, Any] = {}
        routing = state.get("routing")
        queue = state.get("queue", [])
        parallel = False
        if routing is None:
            decision = await call_structured(
                deps,
                "supervisor",
                RoutingDecision,
                {"message": state["message"], "history": state.get("history", [])},
            )
            routing = decision.model_dump()
            update["routing"] = routing
            queue = plan_queue(decision, state["message"])
            parallel = decision.mode == "parallel"
            await deps.tracer.record(
                "node", "supervisor", "routing", intent=decision.intent, mode=decision.mode,
                targets=decision.targets,
            )  # fmt: skip
            if decision.mode == "escalate":
                return {**update, "queue": [], "dispatch": [],
                        "escalation_reasons": ["supervisor_handoff"]}  # fmt: skip
        dispatch, rest = schedule(queue, state.get("results", {}), state["message"], parallel)
        seen = set(state.get("signatures", []))
        signatures = [signature(t) for t in dispatch]
        if seen & set(signatures) or len(set(signatures)) != len(signatures):
            await deps.tracer.record("policy", "supervisor", "loop_guard", "stopped")
            return {**update, "queue": [], "dispatch": [],
                    "escalation_reasons": ["loop_detected"]}  # fmt: skip
        if dispatch:
            deps.budget.hop(len(dispatch))
            await deps.tracer.record(
                "node", "supervisor", "delegate",
                targets=[t["agent"] for t in dispatch],
                parallel=len(dispatch) > 1,
                requested_by_agent=any(t.get("delegated") for t in dispatch),
            )  # fmt: skip
        return {**update, "queue": rest, "dispatch": dispatch, "signatures": signatures}
    except EXPECTED as exc:
        if isinstance(exc, BudgetExceeded):
            await deps.tracer.record("policy", "supervisor", "budget", "stopped", limit=exc.limit)
        return {"dispatch": [], "queue": [], "escalation_reasons": [failure_reason(exc)]}


HUMAN_OFFER = 'You can reply "talk to a human" to reach our team.'
DIRECT_TEXT = {
    "smalltalk": "Hello! I can answer questions from our help articles. What do you need?",
    "clarify": "Could you tell me a bit more about what you need help with?",
    "out_of_scope": "I can only help with questions about this store. " + HUMAN_OFFER,
}


PENDING = frozenset({"proposed", "existing"})
# Statuses that are a complete, honest answer rather than a failed turn.
_OUTCOMES = {
    "ok": "answered", "proposed": "action_pending", "existing": "action_pending",
    "denied": "denied", "verification_required": "verification_required",
    "needs_order_ref": "clarify", "needs_item": "clarify",
}  # fmt: skip


def _as_claims(claims: list[dict[str, Any]]) -> list[Claim]:
    return [Claim(text=c["text"], ref=c["ref"], quote=c["quote"]) for c in claims]


def unanswered_note(parts: list[str]) -> str:
    """Names the gap using only the customer's own words (quoted and truncated)."""
    quoted = "; ".join(f"\u201c{' '.join(p.split())[:120]}\u201d" for p in parts[:3])
    return f"I couldn't find an answer in our help articles to this part: {quoted}. {HUMAN_OFFER}"


def _citation(number: int, claim: dict[str, Any], passage: dict[str, Any]) -> dict[str, Any]:
    """A snapshot: chunk ids disappear on re-index, so the message keeps the cited text."""
    return {
        "ref": number,
        "chunk_id": passage["chunk_id"],
        "document_id": passage["document_id"],
        "document_title": passage["document_title"],
        "version": passage["version"],
        "section_path": passage["section_path"],
        "page": passage["page"],
        "row": passage["row"],
        "quote": claim["quote"],
        "snippet": passage["content"][:600],
    }


async def synthesize(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    routing = state.get("routing") or {}
    results = state.get("results", {})
    knowledge, transaction = results.get("knowledge"), results.get("transaction")
    if knowledge is None and transaction is None:
        intent = routing.get("intent", "clarify")
        text = DIRECT_TEXT.get(intent, DIRECT_TEXT["clarify"])
        if intent == "clarify":
            text = safe_question(routing.get("clarifying_question")) or text
        outcome = "clarify" if intent == "clarify" else "smalltalk"
        return {"draft": {"kind": "direct", "text": text, "citations": [], "outcome": outcome}}

    claims: list[dict[str, Any]] = list(knowledge["claims"]) if knowledge else []
    if len(claims) > 1:
        try:
            plan = await call_structured(
                deps, "synthesis", SynthesisPlan,
                {"message": state["message"],
                 "claims": [{"id": c["id"], "text": c["text"]} for c in claims]},
            )  # fmt: skip
            by_id = {c["id"]: c for c in claims}
            chosen = [by_id[i] for i in dict.fromkeys(plan.claim_ids) if i in by_id]
            if chosen:
                assert knowledge is not None  # noqa: S101
                # Ordering is the model's job. Dropping is allowed only if nothing the
                # customer asked becomes unanswered.
                question = (state.get("routing") or {}).get("knowledge_query") or state["message"]
                before = gaps(question, _as_claims(claims), knowledge["evidence"])
                after = gaps(question, _as_claims(chosen), knowledge["evidence"])
                kept_all = chosen + [c for c in claims if c not in chosen]
                claims = chosen if len(after) <= len(before) else kept_all
        except (BudgetExceeded, LLMError):  # claims are already verified: keep their order
            await deps.tracer.record("error", "supervisor", "synthesis_fallback", "fallback")

    sentences: list[str] = []
    citations: list[dict[str, Any]] = []
    for number, claim in enumerate(claims, 1):
        assert knowledge is not None  # noqa: S101 - claims only come from knowledge
        passage = next(e for e in knowledge["evidence"] if e["ref"] == claim["ref"])
        body = re.sub(r"\s*\[\d+\]", "", claim["text"]).strip()
        sentences.append(f"{body} [{number}]")
        citations.append(_citation(number, claim, passage))
    parts = [" ".join(sentences)] if sentences else []
    advisory = bool(knowledge and knowledge.get("advisory"))
    if knowledge is not None and not claims and not advisory:
        parts.append(
            "I couldn't find information in our help articles that answers that question."
            + ("" if transaction else f" {HUMAN_OFFER}")
        )
    if claims and knowledge and knowledge.get("unanswered") and not advisory:
        parts.append(unanswered_note(knowledge["unanswered"]))
    status = None
    if transaction is not None:
        status = transaction["status"]
        parts.append(transaction["reply"])
    if status in PENDING:
        outcome = "action_pending"
    elif claims:
        complete = status in (None, "ok") and not (knowledge or {}).get("unanswered")
        outcome = "answered" if complete else "partial"
    elif status is not None:
        outcome = _OUTCOMES.get(status, "unavailable")
    else:
        outcome = "abstained"
    update: dict[str, Any] = {
        "draft": {"kind": "answer", "text": "\n\n".join(parts), "citations": citations,
                  "outcome": outcome}
    }  # fmt: skip
    if outcome in FAILED_OUTCOMES and state.get("prior_failures", 0) >= 1:
        update["escalation_reasons"] = ["repeated_failure"]
    return update
