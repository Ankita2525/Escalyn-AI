"""Telling the customer what happened, from the action record only, and escalating when the
outcome needs a person. Idempotent: one notice per action event.

The same ownership rule as chat replies applies: once a person owns the conversation, the AI
posts nothing. The action record (visible to customer and operator) stays the verified truth.
"""

from uuid import UUID, uuid4

from sqlalchemy import select

from app.db import set_context
from app.models import Action, AuditLog, Conversation, Handoff, Message
from app.modules.actions.executor import Engine
from app.modules.actions.replies import describe, outcome_text
from app.modules.actions.service import history_lines
from app.modules.actions.store import lock_action, ownership_intact, reject_unsent, utcnow
from app.modules.agents.contracts import HandoffSummary
from app.modules.agents.rules import claims_completed_action

# Rejections that already have their own explanation (or happen because a person took over).
SILENT = frozenset({"human_takeover", "superseded", "turn_suppressed", "escalated"})
ESCALATE = {"failed": "action_failed", "unknown_outcome": "action_outcome_unknown"}
EVENTS = ("awaiting_approval", "succeeded", "failed", "rejected", "unknown_outcome")


async def report(engine: Engine, tenant_id: UUID, action_id: UUID) -> str | None:
    async with engine.sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        locked = await lock_action(db, tenant_id, action_id)
        if locked is None:
            return None
        conversation, action = locked
        state = action.state
        if state not in EVENTS or (state == "rejected" and action.error_code in SILENT):
            return None
        if not _may_speak(conversation, action):
            return None
        seen = await db.scalar(
            select(Message.id).where(Message.action_id == action.id, Message.action_event == state)
        )
        if seen:
            return None
        result = action.result or {}
        content = outcome_text(action.type, action.params, state, result, action.error_code)
        if claims_completed_action(content) and not (
            state == "succeeded" and result.get("verified") is True
        ):
            raise RuntimeError("Blocked an unverified completion claim")
        db.add(
            Message(
                id=uuid4(),
                tenant_id=tenant_id,
                conversation_id=conversation.id,
                role="ai",
                content=content,
                citations=[],
                action_id=action.id,
                action_event=state,
                sensitive=True,
            )  # fmt: skip
        )
        conversation.last_message_at = utcnow()
        if state in ESCALATE:
            await _escalate(db, conversation, action, ESCALATE[state])
        return content


def _may_speak(conversation: Conversation, action: Action) -> bool:
    if action.retry_authorized_by:  # a staff-driven retry: the person is handling the chat
        return False
    return ownership_intact(conversation, action)


async def _escalate(db, conversation: Conversation, action: Action, reason: str) -> None:  # type: ignore[no-untyped-def]
    """Hand the conversation to a person with the action history, written by rules only."""
    await db.flush()
    history, completed = await history_lines(db, conversation.id)
    what = describe(action.type, action.params)
    summary = HandoffSummary(
        reasons=[reason], category="billing" if action.type == "request_refund" else "order",
        priority="high", customer_issue=f"Customer asked to {what}. State: {action.state}.",
        evidence_refs=[], completed_actions=completed, action_history=history,
        unavailable_operations=[], open_questions=["What does the commerce system show?"],
        suggested_next_step=(
            "Reconcile the action before doing anything else. Do not submit it again by hand."
            if action.state == "unknown_outcome"
            else "Review the failure reason and reply to the customer."
        ),
        drafted_by="fallback_rules",
    )  # fmt: skip
    db.add(
        Handoff(
            tenant_id=action.tenant_id,
            conversation_id=conversation.id,
            action_id=action.id,
            summary=summary.model_dump(),
            reason=reason,
            category=summary.category,
            priority="high",
        )  # fmt: skip
    )
    conversation.owner_type, conversation.owner_user_id = "human", None
    conversation.status, conversation.priority = "escalated", "high"
    conversation.ownership_epoch += 1
    conversation.version += 1  # blocks any AI turn in flight
    await reject_unsent(db, conversation.id, "escalated")
    db.add(
        AuditLog(
            tenant_id=action.tenant_id,
            actor_type="system",
            actor_id="action-engine",
            action="conversation.escalated",
            target=str(conversation.id),
            detail={"reasons": [reason], "action_id": str(action.id)},
        )  # fmt: skip
    )
