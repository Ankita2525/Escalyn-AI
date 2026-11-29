"""Voice rate and concurrency limits. In process (like the live-stream limits): voice keeps
no rows to count, by design. Per session AND per tenant, so new sessions do not escape it."""

import asyncio
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import HTTPException


class VoiceLimiter:
    def __init__(self, per_session_minute: int, per_tenant_minute: int,
                 tenant_concurrent: int) -> None:  # fmt: skip
        self.per_session, self.per_tenant = per_session_minute, per_tenant_minute
        self.tenant_concurrent = tenant_concurrent
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.active_sessions: set[UUID] = set()
        self.active_tenants: dict[UUID, int] = defaultdict(int)
        self.lock = asyncio.Lock()

    def _over(self, key: str, limit: int, now: float) -> bool:
        window = self.hits[key]
        while window and window[0] < now - 60:
            window.popleft()
        return len(window) >= limit

    @asynccontextmanager
    async def slot(self, kind: str, tenant: UUID, session: UUID) -> AsyncIterator[None]:
        async with self.lock:
            now = time.monotonic()
            if session in self.active_sessions:
                raise HTTPException(429, "One voice request at a time, please.",
                                    {"Retry-After": "2"})  # fmt: skip
            if self.active_tenants[tenant] >= self.tenant_concurrent:
                raise HTTPException(503, "Voice is busy right now. Please type your message.",
                                    {"Retry-After": "5"})  # fmt: skip
            s_key, t_key = f"{kind}:s:{session}", f"{kind}:t:{tenant}"
            if self._over(s_key, self.per_session, now) or self._over(t_key, self.per_tenant, now):
                raise HTTPException(429, "Too many voice requests. Please wait a moment.",
                                    {"Retry-After": "30"})  # fmt: skip
            self.hits[s_key].append(now)
            self.hits[t_key].append(now)
            self.active_sessions.add(session)
            self.active_tenants[tenant] += 1
        try:
            yield
        finally:
            async with self.lock:
                self.active_sessions.discard(session)
                self.active_tenants[tenant] -= 1
