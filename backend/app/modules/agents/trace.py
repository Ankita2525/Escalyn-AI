"""Execution traces: what actually ran, when, for how long, with what outcome.

Only metadata is stored (names, statuses, counts, refs, codes). Never prompts, completions,
model reasoning, document text or exception messages.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import set_context
from app.models import TraceEvent


class Tracer:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], tenant_id: UUID, run_id: UUID
    ) -> None:
        self._sessions, self._tenant, self._run = sessions, tenant_id, run_id

    async def record(
        self,
        kind: str,
        agent: str,
        name: str,
        status: str = "ok",
        *,
        started: datetime | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        **attrs: Any,
    ) -> None:
        now = datetime.now(UTC)
        started = started or now
        try:  # written at once, so a crashed turn still shows what it did
            async with self._sessions() as db, db.begin():
                await set_context(db, tenant_id=self._tenant)
                db.add(
                    TraceEvent(
                        tenant_id=self._tenant,
                        run_id=self._run,
                        kind=kind,
                        agent=agent,
                        name=name,
                        status=status,
                        started_at=started,
                        duration_ms=int((now - started).total_seconds() * 1000),
                        tokens_in=tokens_in,
                        tokens_out=tokens_out,
                        attrs=attrs,
                    )
                )
        except Exception as exc:  # observability must not break the customer's turn
            structlog.get_logger().warning("trace_write_failed", error_type=type(exc).__name__)
