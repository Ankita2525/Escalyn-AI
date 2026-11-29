"""Every change of who owns a conversation, in one place.

Rules that hold for all of them (call with the conversation row locked):
  * `version` changes, so an AI turn already in flight can no longer publish;
  * `ownership_epoch` changes, so no action authorized before the change can ever run;
  * nothing unsent survives a move away from the AI. A request already being sent cannot
    be recalled.
"""

from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Action, AuditLog, Conversation, Handoff, Membership, Message, Notification
from app.modules.actions.service import history_lines
from app.modules.actions.store import SYSTEM, Actor, reject_unsent, utcnow
from app.modules.agents.contracts import HandoffSummary
from app.modules.agents.specialists import handoff_message

SUPERVISORS = ("admin", "manager")
RESOLVED_NOTICE = "Our support team marked this conversation as resolved."
REOPENED_NOTICE = "Our support team reopened this conversation."


def audit(
    db: AsyncSession,
    conversation: Conversation,
    actor: Actor,
    action: str,
    detail: dict[str, str] | None = None,
) -> None:
    db.add(
        AuditLog(
            tenant_id=conversation.tenant_id,
            actor_type=actor.type,
            actor_id=actor.id,
            action=action,
            target=str(conversation.id),
            detail=detail or {},
        )  # fmt: skip
    )


def notice(db: AsyncSession, conversation: Conversation, content: str) -> None:
    db.add(
        Message(
            id=uuid4(),
            tenant_id=conversation.tenant_id,
            conversation_id=conversation.id,
            role="system",
            content=content,
            citations=[],
        )  # fmt: skip
    )
    conversation.last_message_at = utcnow()


async def accept_handoffs(db: AsyncSession, conversation_id: UUID, user_id: UUID) -> None:
    rows = await db.scalars(
        select(Handoff).where(
            Handoff.conversation_id == conversation_id, Handoff.accepted_by.is_(None)
        )
    )
    for handoff in rows:
        handoff.accepted_by, handoff.accepted_at = user_id, utcnow()


async def request_human(db: AsyncSession, conversation: Conversation, session_id: UUID) -> bool:
    """The customer's "talk to a person" button: rules only, no model call, so it works
    when the model is down and during a live AI turn. Returns False if already with people."""
    if conversation.status == "resolved":
        raise HTTPException(409, "This conversation is resolved. Start a new one.")
    if conversation.owner_type == "human":
        return False
    history, completed = await history_lines(db, conversation.id)
    reasons = ["explicit_human_request"]
    summary = HandoffSummary(
        reasons=reasons, category="other", priority="normal",
        customer_issue="The customer used the 'Talk to a person' button.",
        evidence_refs=[], completed_actions=completed, action_history=history,
        unavailable_operations=[], open_questions=[],
        suggested_next_step="Read the conversation and reply to the customer.",
        drafted_by="fallback_rules",
    )  # fmt: skip
    db.add(
        Handoff(
            tenant_id=conversation.tenant_id,
            conversation_id=conversation.id,
            summary=summary.model_dump(),
            reason=reasons[0],
            category="other",
            priority="normal",
        )  # fmt: skip
    )
    conversation.owner_type, conversation.owner_user_id = "human", None
    conversation.status = "escalated"
    conversation.version += 1
    conversation.ownership_epoch += 1
    await reject_unsent(db, conversation.id, "escalated")
    notice(db, conversation, handoff_message(reasons))
    audit(db, conversation, Actor("customer", str(session_id)), "conversation.escalated")
    return True


async def role_of(db: AsyncSession, tenant_id: UUID, user_id: UUID) -> str | None:
    role: str | None = await db.scalar(
        select(Membership.role).where(
            Membership.tenant_id == tenant_id, Membership.user_id == user_id
        )
    )
    return role


async def assign(
    db: AsyncSession,
    conversation: Conversation,
    actor_id: UUID,
    actor_role: str,
    assignee: UUID | None,
) -> None:
    """Assigning gives the conversation to people. `None` returns it to the human queue.
    Operators may only claim unowned work or give up their own."""
    if conversation.status == "resolved":
        raise HTTPException(409, "This conversation is resolved. Reopen it first.")
    if actor_role not in SUPERVISORS:
        claiming = assignee == actor_id and conversation.owner_user_id in (None, actor_id)
        releasing = assignee is None and conversation.owner_user_id == actor_id
        if not (claiming or releasing):
            raise HTTPException(403, "Only a manager or admin can assign other people's work")
    if assignee is not None and await role_of(db, conversation.tenant_id, assignee) is None:
        raise HTTPException(404, "That person is not a member of this organization")
    if conversation.owner_type == "human" and conversation.owner_user_id == assignee:
        return
    was_ai = conversation.owner_type == "ai"
    if was_ai and assignee is None:
        raise HTTPException(409, "The AI owns this conversation. Assign it to a person.")
    actor = Actor("user", str(actor_id))
    conversation.owner_type, conversation.owner_user_id = "human", assignee
    conversation.status = "escalated"
    conversation.version += 1
    conversation.ownership_epoch += 1
    await reject_unsent(db, conversation.id, "human_takeover", actor)
    if assignee is not None:
        await accept_handoffs(db, conversation.id, assignee)
        if assignee != actor_id:
            db.add(
                Notification(
                    tenant_id=conversation.tenant_id,
                    conversation_id=conversation.id,
                    kind="assigned",
                    recipient_user_id=assignee,
                    dedupe_key=f"assigned:{conversation.id}:{conversation.version}",
                )  # fmt: skip
            )
    audit(
        db, conversation, actor, "conversation.assigned",
        {"assignee": str(assignee) if assignee else "queue"},
    )  # fmt: skip


def require_handler(conversation: Conversation, user_id: UUID, role: str) -> None:
    """Resolving needs the owner, or a manager or admin once people own the conversation."""
    if conversation.owner_type != "human":
        raise HTTPException(409, "The AI owns this conversation. Take it over first.")
    if conversation.owner_user_id != user_id and role not in SUPERVISORS:
        raise HTTPException(403, "Only the assigned person, a manager or an admin can do this")


async def resolve(db: AsyncSession, conversation: Conversation, user_id: UUID, role: str) -> None:
    if conversation.status == "resolved":
        raise HTTPException(409, "This conversation is already resolved")
    require_handler(conversation, user_id, role)
    open_outcome = await db.scalar(
        select(Action.id)
        .where(
            Action.conversation_id == conversation.id,
            Action.state.in_(("executing", "unknown_outcome")),
        )
        .limit(1)
    )
    if open_outcome:
        raise HTTPException(409, "An action has an unresolved outcome. Reconcile it first.")
    conversation.status = "resolved"
    conversation.version += 1
    conversation.ownership_epoch += 1
    await reject_unsent(db, conversation.id, "human_takeover", SYSTEM)
    await accept_handoffs(db, conversation.id, user_id)
    notice(db, conversation, RESOLVED_NOTICE)
    audit(db, conversation, Actor("user", str(user_id)), "conversation.resolved")


async def reopen(db: AsyncSession, conversation: Conversation, user_id: UUID) -> None:
    """A reopened conversation belongs to the person who reopened it, never silently to
    the AI. They can release it afterwards."""
    if conversation.status != "resolved":
        raise HTTPException(409, "This conversation is not resolved")
    conversation.status = "escalated"
    conversation.owner_type, conversation.owner_user_id = "human", user_id
    conversation.version += 1
    conversation.ownership_epoch += 1
    notice(db, conversation, REOPENED_NOTICE)
    audit(db, conversation, Actor("user", str(user_id)), "conversation.reopened")
