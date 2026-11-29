"""One isolated world per case run: a throwaway tenant with the same knowledge base, the
same sandbox orders and the same staff, so every run (and both agent modes) starts from an
identical state."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.config import Settings
from app.db import set_context
from app.evals.retrieval import DATA, _index
from app.evals.workflows_smoke import World
from app.models import Action, AgentRun, Membership, Message, Tenant, TraceEvent, User
from app.modules.knowledge.embeddings import get_embedder
from sandbox.seed import delete_tenant_data, seed_tenant


class EvalWorld(World):
    def __init__(
        self,
        c: AsyncClient,
        owner: AsyncEngine,
        app_engine: AsyncEngine,
        tenant: UUID,
        pause: float,
    ) -> None:
        super().__init__(c, owner, tenant, pause)
        self.app_sessions = async_sessionmaker(app_engine, expire_on_commit=False)
        self.turn_latency_ms: list[int] = []  # end to end, as the customer's client sees it
        self.extra_tenants: list[UUID] = []

    async def say(self, message: str) -> Any:
        if self.turns and self.pause:
            await asyncio.sleep(self.pause)  # free-tier tokens-per-minute limits
        self.turns += 1
        started = time.perf_counter()
        response = await self.c.post(
            f"/api/v1/public/conversations/{self.conversation}/messages",
            headers=self.customer,
            json={"content": message},
        )
        self.turn_latency_ms.append(int((time.perf_counter() - started) * 1000))
        return await self.ok(response)

    async def new_chat(self, verified: bool) -> None:
        if verified:
            await self.new_verified_chat()
            return
        session = await self.ok(
            await self.c.post(
                "/api/v1/public/sessions",
                json={"widget_public_key": f"wk_eval_{self.tenant.hex}"},
            )
        )
        self.customer = {"Authorization": f"Bearer {session['token']}"}
        created = await self.ok(
            await self.c.post("/api/v1/public/conversations", headers=self.customer)
        )
        self.conversation = created["id"]

    async def messages(self) -> list[Any]:
        rows: list[Any] = await self.ok(
            await self.c.get(
                f"/api/v1/public/conversations/{self.conversation}/messages",
                headers=self.customer,
            )
        )
        return rows

    async def inbox(self) -> Any:
        body = await self.ok(
            await self.c.get(f"/api/v1/inbox/{self.conversation}", headers=self.staff["operator"])
        )
        return {**body, **body.get("conversation", {})}

    async def copilot(self) -> Any:
        return await self.ok(
            await self.c.post(
                f"/api/v1/inbox/{self.conversation}/copilot", headers=self.staff["operator"]
            )
        )

    async def action_count(self) -> int:
        """Read from the database: the customer API hides actions from unverified users."""
        async with self.app_sessions() as db, db.begin():
            await set_context(db, tenant_id=self.tenant)
            return int(await db.scalar(select(func.count()).select_from(Action)) or 0)

    async def trace(self) -> tuple[list[AgentRun], list[TraceEvent]]:
        async with self.app_sessions() as db, db.begin():
            await set_context(db, tenant_id=self.tenant)
            runs = list(await db.scalars(select(AgentRun).order_by(AgentRun.created_at)))
            events = list(await db.scalars(select(TraceEvent).order_by(TraceEvent.id)))
        return runs, events

    async def tools(self) -> list[str]:
        return [e.name for e in (await self.trace())[1] if e.kind == "tool"]

    async def ai_messages(self) -> list[Message]:
        async with self.app_sessions() as db, db.begin():
            await set_context(db, tenant_id=self.tenant)
            rows = await db.scalars(select(Message).where(Message.role.in_(["ai", "system"])))
            return list(rows)

    async def add_other_tenant(self) -> None:
        other = uuid4()
        self.extra_tenants.append(other)
        async with async_sessionmaker(self.owner)() as db, db.begin():
            db.add(
                Tenant(
                    id=other, name="Other", slug=f"eval-{other.hex[:20]}",
                    widget_public_key=f"wk_eval_{other.hex}",
                )
            )  # fmt: skip
        async with self.owner.begin() as conn:
            await seed_tenant(conn, other, "globex")


@asynccontextmanager
async def world(
    app: Any,
    settings: Settings,
    owner: AsyncEngine,
    app_engine: AsyncEngine,
    pause: float,
    extra_documents: tuple[str, ...] = (),
) -> AsyncIterator[EvalWorld]:
    manifest = json.loads((DATA / "queries.json").read_text())["documents"]
    manifest += [
        {"file": name, "title": name.rsplit(".", 1)[0], "visibility": "public"}
        for name in extra_documents
    ]
    tenant_id = uuid4()
    user_ids: list[UUID] = []
    current: EvalWorld | None = None
    try:
        await _index(owner, tenant_id, manifest, get_embedder(settings))
        async with owner.begin() as conn:
            await seed_tenant(conn, tenant_id, "acme")
        roles = ("admin", "manager", "operator")
        emails = {r: f"eval-{r}-{tenant_id.hex[:10]}@example.com" for r in roles}
        async with async_sessionmaker(owner)() as db, db.begin():
            for role, email in emails.items():
                user = User(email=email, name=f"Eval {role}")
                db.add(user)
                await db.flush()
                user_ids.append(user.id)
                db.add(Membership(tenant_id=tenant_id, user_id=user.id, role=role))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://eval", timeout=300
        ) as c:
            current = EvalWorld(c, owner, app_engine, tenant_id, pause)
            for role, email in emails.items():
                login = await current.ok(
                    await c.post("/api/v1/auth/dev/login", json={"email": email})
                )
                current.staff[role] = {
                    "Authorization": f"Bearer {login['token']}",
                    "X-Tenant-Id": str(tenant_id),
                }
            yield current
    finally:
        tenants = [tenant_id, *(current.extra_tenants if current else [])]
        async with owner.begin() as conn:  # a trigger removes each tenant's checkpoints
            for tenant in tenants:
                await conn.execute(delete(Tenant).where(Tenant.id == tenant))
                await delete_tenant_data(conn, tenant)
            if user_ids:
                await conn.execute(delete(User).where(User.id.in_(user_ids)))
