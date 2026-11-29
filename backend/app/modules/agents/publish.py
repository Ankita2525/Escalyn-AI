"""The only code that can post an AI reply. One short transaction re-checks everything that
may have changed while models were running."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import set_context
from app.models import AgentRun, AuditLog, Conversation, Handoff, Message, OperatorSuggestion
from app.modules.actions.store import reject_unsent
from app.modules.agents.deps import TurnDeps
from app.modules.agents.state import TurnState

STALE_EVIDENCE_TEXT = "Our help articles changed while I was answering. Please ask again."


async def citations_still_public(
    db: AsyncSession, tenant_id: UUID, citations: list[dict[str, Any]]
) -> bool:
    """A document may have been deleted, replaced or made internal mid-turn. FOR SHARE keeps
    it from changing between this check and the commit."""
    ids = list({UUID(c["chunk_id"]) for c in citations})
    if not ids:
        return True
    rows = await db.execute(
        text(
            "SELECT c.id FROM chunks c JOIN documents d "
            "ON d.tenant_id = c.tenant_id AND d.id = c.document_id "
            "WHERE c.tenant_id = :tenant AND c.id = ANY(CAST(:ids AS uuid[])) "
            "AND c.visibility = 'public' AND d.visibility = 'public' "
            "AND d.deleted_at IS NULL AND d.current_version_id = c.version_id "
            "FOR SHARE OF d"
        ),
        {"tenant": tenant_id, "ids": ids},
    )
    return len(rows.all()) == len(ids)


async def publish(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    draft, handoff = state["draft"], state.get("handoff")
    assert draft is not None  # noqa: S101
    async with deps.sessions() as db, db.begin():
        await set_context(db, tenant_id=deps.tenant_id, audience="public")
        # Lock order everywhere: conversation, then run.
        conversation = await db.scalar(
            select(Conversation).where(Conversation.id == deps.conversation_id).with_for_update()
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == deps.run_id).with_for_update())
        if conversation is None or run is None:
            raise RuntimeError("Turn rows are not visible")
        if run.status != "running" or run.lease_owner != deps.lease_owner:
            publication: dict[str, Any] = {"status": "lost_lease"}  # someone else owns the turn
        else:
            sensitive = bool((state.get("results", {}).get("transaction") or {}).get("sensitive"))
            publication = await _decide(db, deps, conversation, run, draft, handoff, sensitive)
    await deps.tracer.record(
        "policy", "publish", "ownership_and_version_check", publication["status"],
        reason=publication.get("reason"),
    )  # fmt: skip
    if publication["status"] == "published" and handoff:
        await deps.tracer.record("tool", "escalation", "transfer_ownership", "ok")
    return {"publication": publication}


async def _decide(
    db: AsyncSession,
    deps: TurnDeps,
    conversation: Conversation,
    run: AgentRun,
    draft: dict[str, Any],
    handoff: dict[str, Any] | None,
    sensitive: bool,
) -> dict[str, Any]:
    reason = None
    if conversation.owner_type != "ai":
        reason = "human_takeover"
    elif conversation.status == "resolved":
        reason = "conversation_resolved"
    elif conversation.version != run.expected_version:
        reason = "conversation_changed"  # e.g. taken over and released again mid-turn
    content, citations, outcome = draft["text"], draft["citations"], draft["outcome"]
    if reason is None and not await citations_still_public(db, deps.tenant_id, citations):
        content, citations, outcome = STALE_EVIDENCE_TEXT, [], "abstained"
    now = datetime.now(UTC)
    run.outcome, run.finished_at, run.lease_owner = outcome, now, None
    run.latency_ms = int((now - run.created_at).total_seconds() * 1000)
    if handoff:
        db.add(
            Handoff(
                tenant_id=deps.tenant_id,
                conversation_id=conversation.id,
                run_id=run.id,
                summary=handoff,
                reason=",".join(handoff["reasons"]),
                category=handoff["category"],
                priority=handoff["priority"],
            )  # fmt: skip
        )
    if reason is not None:
        run.status = "suppressed"
        db.add(
            OperatorSuggestion(
                tenant_id=deps.tenant_id,
                conversation_id=conversation.id,
                run_id=run.id,
                content=content,
                citations=citations,
                suppressed_reason=reason,
            )  # fmt: skip
        )
        # The customer never saw this turn's reply: withdraw what it proposed.
        await reject_unsent(db, conversation.id, "turn_suppressed", run_id=run.id)
        return {"status": "suppressed", "reason": reason}
    message = Message(
        id=uuid4(), tenant_id=deps.tenant_id, conversation_id=conversation.id, role="ai",
        content=content, citations=citations, turn_id=run.turn_id, sensitive=sensitive,
    )  # fmt: skip
    db.add(message)
    run.status = "completed"
    conversation.version += 1
    conversation.last_message_at = now
    if handoff:  # ownership moves in the same transaction as the message announcing it
        conversation.owner_type = "human"
        conversation.owner_user_id = None  # queued for any operator
        conversation.status = "escalated"
        conversation.priority = handoff["priority"]
        conversation.ownership_epoch += 1
        await reject_unsent(db, conversation.id, "escalated")
        db.add(
            AuditLog(
                tenant_id=deps.tenant_id,
                actor_type="system",
                actor_id="agent-runtime",
                action="conversation.escalated",
                target=str(conversation.id),
                detail={"reasons": handoff["reasons"], "run_id": str(run.id)},
            )  # fmt: skip
        )
    return {"status": "published", "message_id": str(message.id)}
