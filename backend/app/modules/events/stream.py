"""Server-Sent Events over the committed event outbox.

Each poll is one short transaction that re-authorizes first, so an expired or revoked
session, or a removed staff member, loses the stream within one interval. Events carry
identifiers only; the client refetches through the normal authorized routes, which makes
a duplicate or replayed event harmless.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID

import structlog
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import ConversationEvent

BATCH = 100
# Authenticates, sets the RLS context and returns the WHERE clauses for this subscriber.
Authorize = Callable[[AsyncSession], Awaitable[list[object]]]


@dataclass
class StreamLimiter:
    """Per API process. Enough for the single-process local deployment."""

    counts: dict[str, int] = field(default_factory=dict)

    def acquire(self, key: str, settings: Settings) -> None:
        if (
            self.counts.get(key, 0) >= settings.sse_max_streams_per_principal
            or sum(self.counts.values()) >= settings.sse_max_streams_total
        ):
            raise HTTPException(429, "Too many live connections", {"Retry-After": "10"})
        self.counts[key] = self.counts.get(key, 0) + 1

    def release(self, key: str) -> None:
        left = self.counts.get(key, 0) - 1
        if left > 0:
            self.counts[key] = left
        else:
            self.counts.pop(key, None)


def frame(event: str, data: dict[str, object], seq: int | None = None) -> str:
    head = f"id: {seq}\n" if seq is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def _payload(row: ConversationEvent, seq: int) -> dict[str, object]:
    ref: UUID | None = row.ref
    return {
        "seq": seq,
        "type": row.type,
        "conversation_id": str(row.conversation_id),
        "ref": str(ref) if ref else None,
    }


async def event_stream(
    request: Request,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    limiter: StreamLimiter,
    key: str,
    authorize: Authorize,
    *,
    customer: bool,
    after: int | None,
) -> StreamingResponse:
    column = ConversationEvent.customer_seq if customer else ConversationEvent.tenant_seq
    # Authorization failures must be real HTTP errors, so check before streaming starts.
    async with sessions() as db, db.begin():
        where = await authorize(db)
        head = int(
            await db.scalar(select(func.coalesce(func.max(column), 0)).where(*where)) or 0  # type: ignore[arg-type]
        )
    limiter.acquire(key, settings)

    async def body() -> AsyncIterator[str]:
        started = last_write = time.monotonic()
        try:
            if after is None:
                cursor = head
                yield frame("ready", {"cursor": cursor}, cursor)
            elif after > head:  # a cursor from another database or a restored backup
                cursor = head
                yield frame("reset", {"cursor": cursor}, cursor)
            else:
                cursor = after
                yield frame("ready", {"cursor": cursor})
            while True:
                if time.monotonic() - started >= settings.sse_max_seconds:
                    yield frame("end", {"reason": "rotate"})
                    return
                if await request.is_disconnected():
                    return
                try:
                    async with sessions() as db, db.begin():
                        filters = await authorize(db)
                        rows = (
                            await db.scalars(
                                select(ConversationEvent)
                                .where(*filters, column > cursor)  # type: ignore[arg-type]
                                .order_by(column)
                                .limit(BATCH)
                            )
                        ).all()
                        pending = [(int(getattr(r, column.key)), r) for r in rows]
                except HTTPException as exc:
                    reason = "unauthorized" if exc.status_code in (401, 403, 404) else "error"
                    yield frame("end", {"reason": reason})
                    return
                except Exception as exc:  # the client reconnects with its cursor
                    structlog.get_logger().warning("stream_failed", error_type=type(exc).__name__)
                    yield frame("end", {"reason": "error"})
                    return
                for seq, row in pending:
                    cursor = seq
                    yield frame("change", _payload(row, seq), seq)
                now = time.monotonic()
                if pending:
                    last_write = now
                elif now - last_write >= settings.sse_heartbeat_seconds:
                    last_write = now
                    yield ": keep-alive\n\n"
                if len(pending) < BATCH:
                    await asyncio.sleep(settings.sse_poll_seconds)
        finally:
            limiter.release(key)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
