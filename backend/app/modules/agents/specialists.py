"""The three specialist agents. Each has its own prompt, output contract and tool allowlist.
Expected failures become escalation reasons; unexpected exceptions propagate, which leaves
the turn resumable from its last checkpoint."""

import re
from typing import Any

from app.db import set_context
from app.modules.actions.service import history_lines
from app.modules.agents.budget import BudgetExceeded
from app.modules.agents.completeness import complete_claim, question_parts, unanswered_parts
from app.modules.agents.contracts import (
    Claim,
    GroundingVerdict,
    HandoffDraft,
    HandoffSummary,
    KnowledgeAssessment,
    TransactionPlan,
)
from app.modules.agents.deps import TurnDeps
from app.modules.agents.llm.base import LLMError, MalformedOutput
from app.modules.agents.rules import PRIORITY_FLOOR, grounding_failure, normalise
from app.modules.agents.state import TurnState
from app.modules.agents.structured import call_structured
from app.modules.agents.tools import run_tool

PRIORITIES = ["low", "normal", "high", "urgent"]


def failure_reason(exc: Exception) -> str:
    if isinstance(exc, BudgetExceeded):
        return "budget_exceeded"
    return "malformed_output" if isinstance(exc, MalformedOutput) else "provider_failure"


EXPECTED = (BudgetExceeded, LLMError)


def passages_for_prompt(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "ref": e["ref"],
            "title": e["document_title"],
            "section": e["section_path"],
            "text": e["content"],
        }
        for e in evidence
    ]


async def ground_claims(
    deps: TurnDeps,
    agent: str,
    claims: list[Claim],
    evidence: list[dict[str, Any]],
    question: str,
) -> list[Claim]:
    """Deterministic grounding and completeness checks shared by the multi-agent path, the
    baseline and the copilot."""
    passages = {e["ref"]: e for e in evidence}
    kept: list[Claim] = []
    rejected: list[dict[str, Any]] = []
    repaired: list[dict[str, Any]] = []
    for index, claim in enumerate(claims):
        if reason := grounding_failure(claim, passages):
            rejected.append({"claim": index, "ref": claim.ref, "reason": reason})
            continue
        passage = passages[claim.ref]
        complete, problems = complete_claim(
            claim, passage["content"], passage["section_path"], question
        )
        if complete is not None and (reason := grounding_failure(complete, passages)):
            complete, problems = None, [*problems, reason]
        if complete is None:
            rejected.append(
                {"claim": index, "ref": claim.ref, "reason": "incomplete:" + ",".join(problems)}
            )
            continue
        if problems:
            repaired.append({"claim": index, "ref": claim.ref, "missing": problems})
        if all(normalise(complete.text) != normalise(other.text) for other in kept):
            kept.append(complete)
    if repaired:
        await deps.tracer.record(
            "policy", agent, "completeness_repair", "repaired", repaired=repaired
        )
    await deps.tracer.record(
        "policy", agent, "grounding_checks", "rejected" if rejected else "ok",
        proposed=len(claims), accepted=len(kept), rejected=rejected,
    )  # fmt: skip
    return kept


def claim_dicts(claims: list[Claim]) -> list[dict[str, Any]]:
    return [{"id": f"k{i}", **c.model_dump()} for i, c in enumerate(claims, 1)]


def gaps(question: str, claims: list[Claim], evidence: list[dict[str, Any]]) -> list[str]:
    """Parts of the question that the claims leave unanswered."""
    sections = {e["ref"]: e["section_path"] for e in evidence}
    return unanswered_parts(question, [(c.text, sections[c.ref]) for c in claims])


async def _assess_once(
    deps: TurnDeps,
    question: str,
    customer_message: str,
    prior: dict[str, Any],
    evidence: list[dict[str, Any]],
    prompt_block: str,
    missing: list[str],
    account_part_elsewhere: bool = False,
) -> tuple[list[Claim], KnowledgeAssessment, int]:
    """Returns (verified claims, assessment, claims the model proposed)."""
    payload: dict[str, Any] = {
        "question": question,
        "customer_message": customer_message,
        "prior_agent_results": prior,
        "passages": passages_for_prompt(evidence),
    }
    if missing:
        payload["still_unanswered"] = missing
    assessment = await call_structured(
        deps, "knowledge", KnowledgeAssessment, payload, documents=prompt_block
    )
    answering = {v.ref for v in assessment.passage_verdicts if v.answers_question}
    await deps.tracer.record(
        "policy", "knowledge", "passage_assessment",
        judged=len(assessment.passage_verdicts), answering_refs=sorted(answering),
    )  # fmt: skip
    # A model sometimes reports "insufficient" because the customer's MESSAGE also needs their
    # own order, while judging a passage as answering THIS question. It may say so with
    # needs_account_data, or (seen with a real model, 2026-11-28) leave that flag false while
    # the supervisor has routed the turn to the transaction agent too. Either way the account
    # part belongs to that agent; the claims still face every check below (answering passage,
    # exact quote, completeness, separate verifier). A knowledge-only turn still abstains.
    account_part_only = (assessment.needs_account_data or account_part_elsewhere) and bool(
        answering
    )
    answered = assessment.status == "answered" or account_part_only
    proposed = [c for c in assessment.claims if c.ref in answering] if answered else []
    claims = await ground_claims(deps, "knowledge", proposed, evidence, question)
    if claims:  # semantic check: does the quote support the claim AND answer the question?
        by_ref = {e["ref"]: e for e in evidence}
        verdict = await call_structured(
            deps,
            "verifier",
            GroundingVerdict,
            {
                "question": question,
                "claims": [
                    {
                        "claim_index": i,
                        "text": c.text,
                        "quote": c.quote,
                        "section": by_ref[c.ref]["section_path"],
                        "passage": by_ref[c.ref]["content"],
                    }
                    for i, c in enumerate(claims)
                ],
            },
        )
        passed = {v.claim_index for v in verdict.verdicts if v.supported and v.answers_question}
        # A missing or contradictory verdict counts as unsupported.
        passed -= {
            v.claim_index for v in verdict.verdicts if not (v.supported and v.answers_question)
        }
        await deps.tracer.record(
            "policy", "verifier", "entailment",
            "ok" if len(passed) == len(claims) else "rejected",
            proposed=len(claims), accepted=len(passed),
        )  # fmt: skip
        claims = [c for i, c in enumerate(claims) if i in passed]
    return claims, assessment, len(proposed)


async def assess_and_verify(
    deps: TurnDeps,
    question: str,
    customer_message: str,
    prior: dict[str, Any],
    evidence: list[dict[str, Any]],
    prompt_block: str,
    account_part_elsewhere: bool = False,
) -> tuple[list[Claim], KnowledgeAssessment, list[str]]:
    """The whole grounding pipeline: passage verdicts, quote and completeness checks, then
    a separate verifier. Used for customer replies and for the operator copilot's drafts.

    If the model claimed an answer but a part of the question is still unanswered, it gets
    exactly one more attempt, checked the same way. Returns (claims, assessment, parts
    still unanswered). No claims at all means: abstain."""
    claims, assessment, proposed = await _assess_once(
        deps, question, customer_message, prior, evidence, prompt_block, [],
        account_part_elsewhere,
    )  # fmt: skip
    missing = gaps(question, claims, evidence)
    # An honest "insufficient" is final: retrying would only invite the model to invent.
    if missing and proposed:
        await deps.tracer.record(
            "retry", "knowledge", "completeness", "retrying", unanswered=len(missing)
        )
        try:
            more, _, _ = await _assess_once(
                deps, question, customer_message, prior, evidence, prompt_block, missing,
                account_part_elsewhere,
            )  # fmt: skip
            seen = {normalise(c.text) for c in claims}
            claims = [*claims, *(c for c in more if normalise(c.text) not in seen)][:4]
        except EXPECTED as exc:  # keep what was already verified
            await deps.tracer.record("error", "knowledge", failure_reason(exc), "kept_verified")
        missing = gaps(question, claims, evidence)
    claims, missing = usable(question, claims, missing)
    if missing:
        await deps.tracer.record(
            "policy", "knowledge", "completeness", "incomplete",
            unanswered=len(missing), answered_claims=len(claims),
        )  # fmt: skip
    return claims, assessment, missing


def usable(question: str, claims: list[Claim], missing: list[str]) -> tuple[list[Claim], list[str]]:
    """A single question whose answer is still missing gets no claims: related facts that
    do not answer it would read as if they did."""
    if missing and len(question_parts(question)) == 1:
        return [], missing
    return claims, missing


async def knowledge_agent(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    task = state["task"]
    question: str = task["query"]
    result: dict[str, Any] = {"status": "insufficient", "claims": [], "evidence": []}
    # A policy lookup delegated to explain a proposed action is advisory: it authorizes
    # nothing, so its failure must not cancel the proposal or force a handoff.
    advisory = bool(task.get("advisory"))
    if advisory:
        result["advisory"] = True
    try:
        search = await run_tool(deps, "knowledge", "search_knowledge", {"query": question[:1000]})
        if search.status != "ok" or search.data is None:
            return {
                "results": {"knowledge": {**result, "status": "failed"}},
                "escalation_reasons": [] if advisory else ["tool_failure"],
            }
        data = search.data
        if not data["sufficient"]:  # nothing worth judging: abstain without spending tokens
            result["abstain_reason"] = data["abstain_reason"]
            return {"results": {"knowledge": result}}
        evidence = data["evidence"]
        result["evidence"] = evidence
        # The supervisor's own routing: is the account part of this message someone else's job?
        routed = (state.get("routing") or {}).get("targets") or []
        claims, assessment, missing = await assess_and_verify(
            deps, question, state["message"], task.get("prior", {}), evidence,
            data["prompt_block"], account_part_elsewhere="transaction" in routed,
        )  # fmt: skip
        result["claims"] = claim_dicts(claims)
        if claims and missing:
            result["unanswered"] = missing
        result["status"] = "answered" if claims else "insufficient"
        if assessment.needs_account_data:
            result["follow_up"] = "transaction"
        return {"results": {"knowledge": result}}
    except EXPECTED as exc:  # fail closed: unverified claims are never used
        return {
            "results": {"knowledge": {**result, "status": "failed", "claims": []}},
            "escalation_reasons": [] if advisory else [failure_reason(exc)],
        }


def grounded_order_ref(order_ref: str | None, message: str) -> str | None:
    """Keep an order reference only if the customer actually typed it. A leading "#" is the
    customer's notation, not part of the reference (a real model sometimes copies it)."""
    order_ref = order_ref.strip().lstrip("#") if order_ref else order_ref
    if order_ref and re.search(rf"(?<![\w]){re.escape(order_ref)}(?![\w])", message, re.I):
        return order_ref
    return None


POLICY_QUERY = "How long do I have to report a damaged item?"
_PROPOSAL_TOOLS = frozenset({"request_refund", "cancel_order", "create_support_ticket"})


async def execute_operation(
    deps: TurnDeps, agent: str, operation: str, order_ref: str | None, message: str
) -> dict[str, Any]:
    if operation == "unsupported":
        await deps.tracer.record("policy", agent, "unsupported_request", "refused")
        return {
            "operation": operation,
            "status": "unsupported",
            "order_ref": None,
            "reply": "I can't help with that request here, and nothing has been changed.",
            "escalate": "unsupported_request",
        }
    arguments: dict[str, Any] = {}
    if (
        operation != "lookup_customer"
        and order_ref
        and re.fullmatch(r"[A-Za-z0-9\-]{1,40}", order_ref)
    ):
        arguments["order_ref"] = order_ref
    if operation in _PROPOSAL_TOOLS:
        arguments["customer_text"] = message[:4000]
    tool = await run_tool(deps, agent, operation, arguments)
    result: dict[str, Any] = {
        "operation": operation,
        "kind": tool.kind,
        "order_ref": arguments.get("order_ref"),
    }
    if tool.status == "ok" and tool.data is not None:
        return {**result, **tool.data}
    return {
        **result,
        "status": "failed",
        "reply": "I couldn't complete that lookup, and nothing has been changed.",
        "escalate": "tool_failure",
    }


async def transaction_agent(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    try:
        plan = await call_structured(
            deps,
            "transaction",
            TransactionPlan,
            {"message": state["message"], "prior_agent_results": state["task"].get("prior", {})},
        )
        order_ref = grounded_order_ref(plan.order_ref, state["message"])
        result = await execute_operation(
            deps, "transaction", plan.operation, order_ref, state["message"]
        )
        if plan.needs_policy:
            result["follow_up"] = "knowledge"
        elif plan.operation == "request_refund" and result["status"] == "proposed":
            # Specialist collaboration: explain the applicable policy next to the proposal.
            result.update(follow_up="knowledge", follow_up_query=POLICY_QUERY)
        escalate = result.pop("escalate", None)
        return {
            "results": {"transaction": result},
            "escalation_reasons": [escalate] if escalate else [],
        }
    except EXPECTED as exc:
        return {
            "results": {"transaction": {"operation": "unsupported", "status": "failed"}},
            "escalation_reasons": [failure_reason(exc)],
        }


def _priority(reasons: list[str], proposed: str) -> str:
    """Rules set the minimum. The model can raise priority, never lower it below the floor."""
    floors = [PRIORITY_FLOOR.get(r, "normal") for r in reasons]
    return max([proposed, *floors], key=PRIORITIES.index)


def fallback_draft(message: str) -> HandoffDraft:
    return HandoffDraft(
        customer_issue=message[:600] or "See conversation.",
        category="other",
        priority="normal",
        open_questions=[],
        suggested_next_step="Read the conversation and reply to the customer.",
    )


UNFINISHED = frozenset({"unavailable", "failed", "unsupported", "requires_human"})


def build_handoff(
    reasons: list[str],
    draft: HandoffDraft,
    results: dict[str, Any],
    drafted_by: str,
    actions: tuple[list[str], list[str]] = ([], []),
) -> dict[str, Any]:
    knowledge = results.get("knowledge", {})
    transaction = results.get("transaction")
    cited = {c["ref"] for c in knowledge.get("claims", [])}
    summary = HandoffSummary(
        reasons=reasons,
        category="safety" if "safety_incident" in reasons else draft.category,
        priority=_priority(reasons, draft.priority),
        customer_issue=draft.customer_issue,
        evidence_refs=[
            f"{e['document_title']} v{e['version']} · {e['section_path']}"
            for e in knowledge.get("evidence", [])
            if e["ref"] in cited
        ],
        completed_actions=actions[1],
        action_history=actions[0],
        unavailable_operations=(
            [transaction["operation"]]
            if transaction and transaction["status"] in UNFINISHED
            else []
        ),
        open_questions=draft.open_questions,
        suggested_next_step=draft.suggested_next_step,
        drafted_by=drafted_by,
    )
    return summary.model_dump()


def handoff_message(reasons: list[str]) -> str:
    text = (
        "I've passed this conversation to our support team. A person will reply here. "
        "Passing it on doesn't change anything on your orders or account."
    )
    if "safety_incident" in reasons:
        text = "If anyone is in immediate danger, contact local emergency services. " + text
    return text


async def escalation_agent(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    """Always succeeds: if the model cannot draft the handoff, rules do."""
    reasons = state.get("escalation_reasons", []) or ["model_requested"]
    results = state.get("results", {})
    draft, drafted_by = fallback_draft(state["message"]), "fallback_rules"
    if not set(reasons) & {"provider_failure", "budget_exceeded", "malformed_output"}:
        try:
            draft = await call_structured(
                deps,
                "escalation",
                HandoffDraft,
                {"message": state["message"], "history": state.get("history", []),
                 "reasons": reasons},
            )  # fmt: skip
            drafted_by = "model"
        except EXPECTED as exc:
            await deps.tracer.record("error", "escalation", failure_reason(exc), "fallback")
    async with deps.sessions() as db, db.begin():
        await set_context(db, tenant_id=deps.tenant_id)
        actions = await history_lines(db, deps.conversation_id)
    text = handoff_message(reasons)
    transaction = results.get("transaction") or {}
    # Say what happened first. A pending proposal is withdrawn by the handoff, so never
    # ask the customer to confirm it.
    if transaction.get("reply") and transaction.get("status") not in ("proposed", "existing"):
        text = f"{transaction['reply']}\n\n{text}"
    return {
        "handoff": build_handoff(reasons, draft, results, drafted_by, actions),
        "draft": {
            "kind": "handoff",
            "text": text,
            "citations": [],
            "outcome": "escalated",
        },
    }
