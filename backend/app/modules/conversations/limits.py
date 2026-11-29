"""Limits that protect model quota. Counted in Postgres (no new infrastructure).

The tenant-wide limits are the real quota protection: creating more sessions or
conversations does not get around them. This is NOT full abuse protection (no per-IP
limits, no authentication of anonymous visitors): keep the demo local.
"""

from datetime import timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import AgentRun, Conversation, CustomerSession, Message
from app.modules.actions.store import utcnow


def _too_many(message: str, retry_after: int) -> HTTPException:
    return HTTPException(429, message, {"Retry-After": str(retry_after)})


async def check_turn_allowed(
    db: AsyncSession, settings: Settings, tenant_id: UUID, session_id: UUID
) -> None:
    """Call inside the transaction that creates the run: the advisory lock makes
    count-then-insert safe across concurrent conversations."""
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"turns:{tenant_id}"},
    )

    async def runs(window: timedelta, *where: object) -> int:
        query = select(func.count()).select_from(AgentRun).where(
            AgentRun.tenant_id == tenant_id, AgentRun.created_at > utcnow() - window,
            *where,  # type: ignore[arg-type]
        )  # fmt: skip
        return int(await db.scalar(query) or 0)

    minute, day = timedelta(minutes=1), timedelta(days=1)
    if await runs(minute, AgentRun.session_id == session_id) >= (
        settings.rate_turns_per_session_per_minute
    ):
        raise _too_many("You're sending messages too quickly. Wait a minute.", 60)
    if await runs(minute) >= settings.rate_turns_per_tenant_per_minute:
        raise _too_many("The assistant is busy. Try again in a minute.", 60)
    if await runs(day) >= settings.rate_turns_per_tenant_per_day:
        raise _too_many("The assistant reached today's demo limit.", 3600)


async def check_session_allowed(db: AsyncSession, settings: Settings, tenant_id: UUID) -> None:
    created = await db.scalar(
        select(func.count()).select_from(CustomerSession).where(
            CustomerSession.tenant_id == tenant_id,
            CustomerSession.created_at > utcnow() - timedelta(hours=1),
        )
    )  # fmt: skip
    if int(created or 0) >= settings.rate_sessions_per_tenant_per_hour:
        raise _too_many("Too many new chat sessions. Try again later.", 600)


async def check_message_allowed(db: AsyncSession, settings: Settings, session_id: UUID) -> None:
    """Applies even while a person owns the chat, where no model quota would stop a flood.
    A soft limit: concurrent sends can slightly exceed it."""
    sent = await db.scalar(
        select(func.count())
        .select_from(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.session_id == session_id,
            Message.role == "customer",
            Message.created_at > utcnow() - timedelta(minutes=1),
        )
    )
    if int(sent or 0) >= settings.rate_messages_per_session_per_minute:
        raise _too_many("You're sending messages too quickly. Wait a minute.", 60)


async def check_conversation_allowed(
    db: AsyncSession, settings: Settings, session_id: UUID
) -> None:
    opened = await db.scalar(
        select(func.count())
        .select_from(Conversation)
        .where(
            Conversation.session_id == session_id,
            Conversation.created_at > utcnow() - timedelta(hours=1),
        )
    )
    if int(opened or 0) >= settings.rate_conversations_per_session_per_hour:
        raise _too_many("Too many new conversations. Try again later.", 600)
