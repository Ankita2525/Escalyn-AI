"""The operator copilot. It reads and suggests; it cannot send, authorize or execute.

No new agent: the Escalation Agent's handoff contract gives summary, intent and next steps,
and the Knowledge Agent's grounding pipeline drafts the reply. Two boundaries are
structural, not prompt instructions:

  * The drafting model only ever receives PUBLIC passages (the same tool customers use).
  * Internal passages are retrieved separately, shown only to staff, and sent to NO model.

Internal notes are never read here. The draft's sentences are verified claims joined by
code, and nothing is published: a person has to edit and send it as their own reply.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.db import set_context
from app.models import Action, Conversation, CopilotDraft, Message
from app.modules.actions.replies import describe
from app.modules.actions.service import history_lines
from app.modules.actions.store import utcnow
from app.modules.agents.budget import Budget
from app.modules.agents.contracts import HandoffDraft
from app.modules.agents.deps import TurnDeps
from app.modules.agents.rules import claims_completed_action, mandatory_escalation
from app.modules.agents.runtime import HISTORY_CHARS, WITHHELD, Runtime
from app.modules.agents.specialists import (
    EXPECTED,
    assess_and_verify,
    failure_reason,
    fallback_draft,
)
from app.modules.agents.structured import call_structured
from app.modules.agents.tools import run_tool
from app.modules.agents.trace import Tracer
from app.modules.knowledge.retrieval import retrieve

HISTORY = 12


class _NoTrace(Tracer):
    """Trace rows belong to customer turns. Copilot results are stored with the draft."""

    async def record(self, *args: Any, **kwargs: Any) -> None:
        return None


def _next_steps(conversation: Conversation, actions: list[Action]) -> list[str]:
    """From action records and ownership, by rules. Never from a model."""
    steps = []
    for a in actions:
        what = describe(a.type, a.params)
        if a.state == "unknown_outcome":
            steps.append(f"Reconcile '{what}' before anyone retries or promises anything.")
        elif a.state == "awaiting_approval":
            steps.append(f"'{what}' is waiting for a manager or admin to decide.")
        elif a.state == "awaiting_confirmation":
            steps.append(f"'{what}' is waiting for the customer to confirm.")
        elif a.state == "failed":
            steps.append(f"'{what}' failed. Check the reason before replying.")
    if conversation.owner_type == "ai":
        steps.append("Take over before replying. The AI currently owns this conversation.")
    return steps[:6]


async def generate(
    runtime: Runtime, tenant_id: UUID, user_id: UUID, conversation_id: UUID
) -> dict[str, Any]:
    settings = runtime.settings
    draft_id = uuid4()
    async with runtime.sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id, audience="staff")
        conversation = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.tenant_id == tenant_id
            )
        )
        if conversation is None:
            raise HTTPException(404, "Conversation not found")
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"copilot:{tenant_id}"},
        )
        used = await db.scalar(
            select(func.count()).select_from(CopilotDraft).where(
                CopilotDraft.tenant_id == tenant_id,
                CopilotDraft.created_at > utcnow() - timedelta(hours=1),
            )
        )  # fmt: skip
        if int(used or 0) >= settings.rate_copilot_per_tenant_per_hour:
            raise HTTPException(429, "Copilot limit reached. Try again later.")
        rows = (
            await db.scalars(
                select(Message)
                .where(
                    Message.conversation_id == conversation_id,
                    Message.role.in_(["customer", "ai", "operator"]),
                )
                .order_by(Message.created_at.desc())
                .limit(HISTORY)
            )
        ).all()
        asked = [m.content for m in rows if m.role == "customer"]
        # "I want a human" says nothing to answer: draft from the latest other question.
        question = next(
            (q for q in asked if "explicit_human_request" not in mandatory_escalation(q)),
            asked[0] if asked else None,
        )
        if question is None:
            raise HTTPException(409, "There is no customer message to work from yet")
        history = [
            {"role": m.role, "content": WITHHELD if m.sensitive else m.content[:HISTORY_CHARS]}
            for m in reversed(rows)
        ]
        actions = list(
            await db.scalars(
                select(Action)
                .where(Action.conversation_id == conversation_id)
                .order_by(Action.created_at)
            )
        )
        action_history, completed = await history_lines(db, conversation_id)
        next_steps = _next_steps(conversation, actions)
        version = conversation.version
        # Stored before any model call so the hourly limit also counts running requests.
        db.add(
            CopilotDraft(
                id=draft_id,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                created_by=user_id,
                conversation_version=version,
            )  # fmt: skip
        )

    budget = Budget(1, 6, 2, settings.agent_max_tokens, settings.agent_turn_deadline_seconds)
    deps = TurnDeps(
        settings=settings, provider=runtime.provider, sessions=runtime.sessions,
        embedder=runtime.embedder, tracer=_NoTrace(runtime.sessions, tenant_id, uuid4()),
        budget=budget, tenant_id=tenant_id, conversation_id=conversation_id, run_id=uuid4(),
        lease_owner="copilot", turn_id=uuid4(), session_id=None, commerce=runtime.commerce,
    )  # fmt: skip

    problems: list[str] = []
    analysis: HandoffDraft = fallback_draft(question)
    analysis_source = "fallback_rules"
    try:
        analysis = await call_structured(
            deps,
            "escalation",
            HandoffDraft,
            {"message": question, "history": history, "reasons": ["operator_assist"]},
        )
        analysis_source = "model"
    except EXPECTED as exc:
        problems.append(f"summary: {failure_reason(exc)}")

    reply, citations = "", []
    try:
        search = await run_tool(deps, "knowledge", "search_knowledge", {"query": question[:1000]})
        if search.status == "ok" and search.data and search.data["sufficient"]:
            evidence = search.data["evidence"]  # public only; the tool hardcodes it
            claims, _, missing = await assess_and_verify(
                deps, question[:1000], question, {}, evidence, search.data["prompt_block"]
            )
            by_ref = {e["ref"]: e for e in evidence}
            claims = [c for c in claims if not claims_completed_action(c.text)]
            sentences = []
            for number, claim in enumerate(claims, 1):
                source = by_ref[claim.ref]
                sentences.append(f"{claim.text.rstrip()} [{number}]")
                citations.append(
                    {
                        "ref": number, "document_title": source["document_title"],
                        "version": source["version"], "section_path": source["section_path"],
                        "quote": claim.quote,
                    }
                )  # fmt: skip
            reply = " ".join(sentences)
            if missing:  # tell the operator, never fill the gap
                gap = "; ".join(" ".join(m.split())[:120] for m in missing[:3])
                problems.append(f"draft: unanswered: {gap}")
        elif search.status != "ok":
            problems.append("draft: search_failed")
    except EXPECTED as exc:
        problems.append(f"draft: {failure_reason(exc)}")

    internal: list[dict[str, Any]] = []
    embedder = runtime.embedder()
    async with runtime.sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id, audience="staff")
        found = await retrieve(
            db, tenant_id=tenant_id, audience="staff", query=question[:1000], embedder=embedder,
            settings=settings, top_k=8,
        )  # fmt: skip
        internal = [
            {
                "document_title": p.document_title, "version": p.version,
                "section_path": p.section_path, "snippet": p.content[:500],
            }
            for p in found.evidence if p.visibility != "public"
        ][:3]  # fmt: skip
        result: dict[str, Any] = {
            "summary": analysis.customer_issue,
            "intent": analysis.category,
            "suggested_priority": analysis.priority,
            "open_questions": analysis.open_questions,
            "analysis_source": analysis_source,
            "model_next_step": analysis.suggested_next_step,
            "next_steps": next_steps,
            "action_history": action_history,
            "verified_actions": completed,
            "suggested_reply": reply,
            "reply_citations": citations,
            "internal_evidence": internal,
            "problems": problems,
            "provider": runtime.provider.name,
            "simulated": runtime.provider.simulated,
        }
        row = await db.get(CopilotDraft, draft_id)
        assert row is not None  # noqa: S101
        row.result = result
    return {"id": draft_id, "conversation_version": version, **result}
