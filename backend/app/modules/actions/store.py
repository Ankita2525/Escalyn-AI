"""Small database helpers shared by the action services. Every function runs inside the
caller's short transaction; none of them performs I/O outside the database.

Lock order everywhere: conversation, then run, then action.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Action,
    ActionTransition,
    AgentRun,
    Conversation,
    Customer,
    CustomerSession,
    PolicyDecision,
)
from app.modules.actions.policy import Decision

OPEN_STATES = (
    "proposed", "awaiting_confirmation", "awaiting_approval", "authorized", "executing",
    "unknown_outcome",
)  # fmt: skip
# Nothing has been sent in these states, so they can be withdrawn.
UNSENT_STATES = ("proposed", "awaiting_confirmation", "awaiting_approval", "authorized")
WAITING_STATES = ("awaiting_confirmation", "awaiting_approval")
FINAL_STATES = ("succeeded", "failed", "rejected")


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Actor:
    type: str  # user | customer | system | agent
    id: str


SYSTEM = Actor("system", "action-engine")


@dataclass(frozen=True)
class VerifiedIdentity:
    """Read from the database on every use. Never from a token, a model or a request body."""

    session_id: UUID
    customer_id: UUID
    customer_ref: str


async def verified_identity(
    db: AsyncSession, tenant_id: UUID, session_id: UUID | None
) -> VerifiedIdentity | None:
    if session_id is None:
        return None
    now = utcnow()
    row = (
        await db.execute(
            select(CustomerSession.customer_id, Customer.external_ref)
            .join(
                Customer,
                (Customer.tenant_id == CustomerSession.tenant_id)
                & (Customer.id == CustomerSession.customer_id),
            )
            .where(
                CustomerSession.tenant_id == tenant_id,
                CustomerSession.id == session_id,
                CustomerSession.verified.is_(True),
                CustomerSession.revoked_at.is_(None),
                CustomerSession.expires_at > now,
                CustomerSession.verified_until > now,
            )
        )
    ).first()
    if row is None or row[0] is None:
        return None
    return VerifiedIdentity(session_id, row[0], row[1])


async def transition(
    db: AsyncSession,
    action: Action,
    to_state: str,
    actor: Actor,
    reason: str | None = None,
    **values: Any,
) -> bool:
    """Guarded update: succeeds only if the row is still in the state we read. The database
    trigger additionally rejects transitions that are not part of the lifecycle."""
    from_state = action.state
    moved = await db.scalar(
        update(Action)
        .where(
            Action.tenant_id == action.tenant_id,
            Action.id == action.id,
            Action.state == from_state,
        )
        .values(state=to_state, **values)
        .returning(Action.id)
        .execution_options(synchronize_session=False)
    )
    if moved is None:
        return False
    db.add(
        ActionTransition(
            tenant_id=action.tenant_id,
            action_id=action.id,
            from_state=from_state,
            to_state=to_state,
            actor_type=actor.type,
            actor_id=actor.id,
            reason=reason,
        )  # fmt: skip
    )
    await db.flush()
    await db.refresh(action)
    return True


def record_decision(
    db: AsyncSession,
    decision: Decision,
    *,
    tenant_id: UUID,
    conversation_id: UUID,
    run_id: UUID | None,
    action_id: UUID | None,
    stage: str,
    operation: str,
) -> None:
    for check in decision.checks:
        detail = {**check.detail, **({"code": check.code} if check.code else {})}
        db.add(
            PolicyDecision(
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                run_id=run_id,
                action_id=action_id,
                stage=stage,
                operation=operation,
                check_name=check.name,
                passed=check.passed,
                detail=detail,
            )  # fmt: skip
        )


async def lock_conversation(db: AsyncSession, conversation_id: UUID) -> Conversation | None:
    row: Conversation | None = await db.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return row


async def lock_action(
    db: AsyncSession, tenant_id: UUID, action_id: UUID
) -> tuple[Conversation, Action] | None:
    conversation_id = await db.scalar(
        select(Action.conversation_id).where(Action.tenant_id == tenant_id, Action.id == action_id)
    )
    if conversation_id is None:
        return None
    conversation = await lock_conversation(db, conversation_id)
    action = await db.scalar(
        select(Action)
        .where(Action.tenant_id == tenant_id, Action.id == action_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if conversation is None or action is None:
        return None
    return conversation, action


def ownership_intact(conversation: Conversation, action: Action) -> bool:
    """AI-initiated work is valid only while the AI has owned the conversation without
    interruption. The epoch changes on every takeover, release and escalation, so taking
    over and releasing again does not revive an old action."""
    return (
        conversation.owner_type == "ai"
        and conversation.status != "resolved"
        and conversation.ownership_epoch == action.ownership_epoch
    )


def unpublished_runs() -> Select[UUID]:
    """Turns whose reply the customer has not received. What they proposed is not yet an
    offer: it is neither shown to the customer nor confirmable."""
    return select(AgentRun.id).where(AgentRun.status.in_(["running", "interrupted"]))


async def reject_unsent(
    db: AsyncSession,
    conversation_id: UUID,
    reason: str,
    actor: Actor = SYSTEM,
    *,
    run_id: UUID | None = None,
) -> list[UUID]:
    """Withdraw everything not yet sent. An executing or uncertain action cannot be recalled."""
    query = select(Action).where(
        Action.conversation_id == conversation_id, Action.state.in_(UNSENT_STATES)
    )
    if run_id:
        query = query.where(Action.run_id == run_id)
    rows = await db.scalars(query.with_for_update().execution_options(populate_existing=True))
    withdrawn = []
    for action in rows.all():
        # An action with a staff-authorized retry is not "unsent": an earlier send may exist.
        if action.send_count > 0:
            continue
        if await transition(db, action, "rejected", actor, reason, error_code=reason):
            withdrawn.append(action.id)
    return withdrawn
