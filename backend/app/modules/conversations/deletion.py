"""Deleting a conversation. Child rows go by foreign-key cascade; LangGraph checkpoints (no
foreign key: they live in schema `lg`) are removed by a database trigger in the SAME
transaction, so a conversation can never be gone while its checkpoints remain.

Audit log entries are kept: they hold identifiers, not message text.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Action, AgentRun, AuditLog, Conversation
from app.modules.actions.store import utcnow


class DeletionBlocked(Exception):
    pass


async def delete_conversation(db: AsyncSession, conversation: Conversation, user_id: UUID) -> None:
    """`conversation` must already be locked FOR UPDATE."""
    live = await db.scalar(
        select(AgentRun.id).where(
            AgentRun.conversation_id == conversation.id,
            AgentRun.status == "running",
            AgentRun.lease_expires_at > utcnow(),
        )  # fmt: skip
    )
    if live:
        raise DeletionBlocked("The AI is still replying. Try again shortly.")
    unresolved = await db.scalar(
        select(Action.id)
        .where(
            Action.conversation_id == conversation.id,
            Action.state.in_(("executing", "unknown_outcome")),
        )
        .limit(1)
    )
    if unresolved:
        raise DeletionBlocked(
            "An action has an unresolved outcome. Reconcile it before deleting its record."
        )
    db.add(
        AuditLog(
            tenant_id=conversation.tenant_id,
            actor_type="user",
            actor_id=str(user_id),
            action="conversation.deleted",
            target=str(conversation.id),
            detail={},
        )  # fmt: skip
    )
    await db.delete(conversation)
    await db.flush()
