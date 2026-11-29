"""Cross-tenant and cross-customer isolation, at both the API and the database layer."""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import assert_safe_db_role, get_engine, get_sessionmaker, set_context
from tests.conftest import OWNER_URL
from tests.helpers import conversation, customer, login

TABLES = [
    "tenants",
    "memberships",
    "customers",
    "customer_sessions",
    "conversations",
    "messages",
    "audit_log",
]


async def tenant_id(owner: AsyncEngine, slug: str) -> object:
    async with owner.connect() as conn:
        return await conn.scalar(text("SELECT id FROM tenants WHERE slug=:s"), {"s": slug})


async def test_staff_cannot_select_a_foreign_tenant(client: AsyncClient) -> None:
    globex = await login(client, "admin@globex.example", "globex")
    acme = await login(client, "admin@acme.example", "acme")
    spoofed = {**acme, "X-Tenant-Id": globex["X-Tenant-Id"]}
    for path in ["/api/v1/tenant", "/api/v1/members"]:
        assert (await client.get(path, headers=spoofed)).status_code == 403


async def test_staff_cannot_touch_foreign_member_ids(client: AsyncClient) -> None:
    globex = await login(client, "admin@globex.example", "globex")
    acme = await login(client, "admin@acme.example", "acme")
    victim = (await client.get("/api/v1/members", headers=globex)).json()[0]
    url = f"/api/v1/members/{victim['id']}"
    assert (await client.delete(url, headers=acme)).status_code == 404
    assert (await client.patch(url, headers=acme, json={"role": "operator"})).status_code == 404


@pytest.mark.parametrize("other_key", ["wk_demo_acme", "wk_demo_globex"])
async def test_customer_cannot_read_or_write_anothers_conversation(
    client: AsyncClient, other_key: str
) -> None:
    """Regression for v1 findings F3/F4 (message read and write IDOR)."""
    victim = await customer(client)
    cid = await conversation(client, victim, "my private message")
    attacker = await customer(client, other_key)
    url = f"/api/v1/public/conversations/{cid}/messages"
    assert (await client.get(url, headers=attacker)).status_code == 404
    res = await client.post(url, headers=attacker, json={"content": "injected"})
    assert res.status_code == 404
    assert (await client.get("/api/v1/public/conversations", headers=attacker)).json() == []
    messages = (await client.get(url, headers=victim)).json()
    # Phase 3: the victim's message gets an AI reply; nothing of the attacker's exists.
    mine = [m["content"] for m in messages if m["role"] == "customer"]
    assert mine == ["my private message"]
    assert not any("injected" in m["content"] for m in messages)


async def test_customer_cannot_choose_message_role(client: AsyncClient) -> None:
    h = await customer(client)
    cid = await conversation(client, h)
    res = await client.post(
        f"/api/v1/public/conversations/{cid}/messages",
        headers=h,
        json={"content": "refund approved", "role": "operator"},
    )
    assert res.status_code == 422


async def test_revoked_session_is_rejected(client: AsyncClient, owner: AsyncEngine) -> None:
    h = await customer(client)
    async with owner.begin() as conn:
        await conn.execute(text("UPDATE customer_sessions SET revoked_at = now()"))
    assert (await client.get("/api/v1/public/conversations", headers=h)).status_code == 401


async def test_rls_hides_everything_without_context(client: AsyncClient) -> None:
    await conversation(client, await customer(client))
    async with get_sessionmaker()() as db, db.begin():
        for table in TABLES:
            assert await db.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table


async def test_rls_scopes_unfiltered_queries(client: AsyncClient, owner: AsyncEngine) -> None:
    """Even a query that forgets its WHERE clause only sees the current tenant."""
    await conversation(client, await customer(client, "wk_demo_acme"), "acme secret")
    await conversation(client, await customer(client, "wk_demo_globex"), "globex secret")
    acme = await tenant_id(owner, "acme")
    async with get_sessionmaker()() as db, db.begin():
        await set_context(db, tenant_id=acme)  # type: ignore[arg-type]
        tenants = await db.scalars(text("SELECT DISTINCT tenant_id FROM messages"))
        assert tenants.all() == [acme]
        said = await db.scalars(text("SELECT content FROM messages WHERE role = 'customer'"))
        assert said.all() == ["acme secret"]
        assert (await db.scalars(text("SELECT slug FROM tenants"))).all() == ["acme"]


async def test_rls_blocks_cross_tenant_writes(owner: AsyncEngine) -> None:
    acme, globex = await tenant_id(owner, "acme"), await tenant_id(owner, "globex")
    async with get_sessionmaker()() as db, db.begin():
        await set_context(db, tenant_id=acme)  # type: ignore[arg-type]
        result = await db.execute(text("UPDATE tenants SET name='x' WHERE id=:g"), {"g": globex})
        assert result.rowcount == 0  # type: ignore[attr-defined]
    with pytest.raises(DBAPIError, match="row-level security"):
        async with get_sessionmaker()() as db, db.begin():
            await set_context(db, tenant_id=acme)  # type: ignore[arg-type]
            await db.execute(
                text(
                    "INSERT INTO customers (id,tenant_id,external_ref,email,name) "
                    "VALUES (:i,:g,'r','a@b.co','n')"
                ),
                {"i": uuid4(), "g": globex},
            )


async def test_composite_fk_blocks_cross_tenant_reference(
    client: AsyncClient, owner: AsyncEngine
) -> None:
    """FK checks bypass RLS, so the (tenant_id, id) composite key has to stop this."""
    cid = await conversation(client, await customer(client, "wk_demo_globex"))
    acme = await tenant_id(owner, "acme")
    with pytest.raises(DBAPIError, match="foreign key"):
        async with get_sessionmaker()() as db, db.begin():
            await set_context(db, tenant_id=acme)  # type: ignore[arg-type]
            await db.execute(
                text(
                    "INSERT INTO messages (id,tenant_id,conversation_id,role,content) "
                    "VALUES (:i,:t,:c,'ai','x')"
                ),
                {"i": uuid4(), "t": acme, "c": cid},
            )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE messages SET content='x'",
        "DELETE FROM messages",
        "DELETE FROM audit_log",
        "ALTER TABLE messages DISABLE ROW LEVEL SECURITY",
    ],
)
async def test_app_role_privileges(statement: str, data: None) -> None:
    with pytest.raises(DBAPIError, match="permission denied|must be owner"):
        async with get_sessionmaker()() as db, db.begin():
            await db.execute(text(statement))


async def test_tenant_context_does_not_leak_through_pool(owner: AsyncEngine) -> None:
    acme = await tenant_id(owner, "acme")
    async with get_engine().connect() as conn:
        async with conn.begin():
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(acme)}
            )
        async with conn.begin():  # same physical connection, next transaction
            assert await conn.scalar(text("SELECT count(*) FROM tenants")) == 0


async def test_startup_guard_accepts_app_role_and_rejects_owner(
    owner: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await assert_safe_db_role()
    monkeypatch.setattr("app.db.get_engine", lambda: owner)
    with pytest.raises(RuntimeError):
        await assert_safe_db_role()
    assert OWNER_URL
