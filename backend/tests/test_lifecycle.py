"""Checkpoint deletion and retention, tenant deletion, quota limits and configuration."""

import asyncio
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.config import Settings, WorkerSettings
from app.delete_tenant import UnresolvedActions, delete_tenant
from app.worker import purge_checkpoints
from tests.agent_helpers import agents, chat, new_conversation
from tests.conftest import APP_URL, OWNER_URL, WORKER_URL
from tests.helpers import customer
from tests.phase4_helpers import (
    CANCEL,
    confirm,
    effects,
    fault,
    propose,
    say,
    sql,
    staff,
    verified_chat,
)

TABLES = ["checkpoints", "checkpoint_blobs", "checkpoint_writes"]


async def checkpoint_rows(owner: AsyncEngine, fragment: str = "") -> int:
    total = 0
    for table in TABLES:
        [row] = await sql(
            owner,
            f"SELECT count(*) AS n FROM lg.{table} WHERE strpos(thread_id, :f) > 0 OR :f = ''",  # noqa: S608
            f=fragment,
        )
        total += int(row.n)
    return total


async def purge(**settings: Any) -> int:
    engine = create_async_engine(WORKER_URL)
    try:
        config = WorkerSettings(**settings)
        return await purge_checkpoints(async_sessionmaker(engine), config)
    finally:
        await engine.dispose()


# ---- deletion ----------------------------------------------------------------------------
async def test_deleting_a_conversation_removes_its_checkpoints_only(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, doomed = await verified_chat(c)
        await propose(c, headers, doomed, CANCEL)  # leaves a paused action workflow
        other_headers, kept = await verified_chat(c)
        await say(c, other_headers, kept, "hello")
        assert await checkpoint_rows(owner, doomed) > 0
        assert await checkpoint_rows(owner, f"{doomed}:action-") > 0
        kept_before = await checkpoint_rows(owner, kept)
        manager = await staff(c, "manager")
        res = await c.delete(f"/api/v1/conversations/{doomed}", headers=manager)
        assert res.status_code == 403
        outsider = await staff(c, "admin", "globex")
        res = await c.delete(f"/api/v1/conversations/{doomed}", headers=outsider)
        assert res.status_code == 404
        res = await c.delete(f"/api/v1/conversations/{doomed}", headers=await staff(c))
        assert res.status_code == 204, res.text
    assert await checkpoint_rows(owner, doomed) == 0
    assert await checkpoint_rows(owner, kept) == kept_before > 0
    for table in ["messages", "actions", "action_transitions", "policy_decisions", "agent_runs"]:
        if table == "action_transitions":
            rows = await sql(owner, "SELECT 1 FROM action_transitions")
        else:
            rows = await sql(
                owner,
                f"SELECT 1 FROM {table} WHERE conversation_id = CAST(:c AS uuid)",  # noqa: S608
                c=doomed,
            )
        assert rows == [], table
    assert await sql(owner, "SELECT 1 FROM audit_log WHERE action = 'conversation.deleted'")


async def test_deletion_and_checkpoint_removal_are_one_transaction(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        await say(c, headers, cid, "hello")
    before = await checkpoint_rows(owner, cid)
    with pytest.raises(RuntimeError, match="abort"):
        async with owner.begin() as conn:
            await conn.execute(
                text("DELETE FROM conversations WHERE id = CAST(:c AS uuid)"), {"c": cid}
            )
            raise RuntimeError("abort")
    assert await checkpoint_rows(owner, cid) == before > 0


async def test_unresolved_actions_block_deletion(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        await fault(c, "cancel", "http_500")
        await confirm(c, headers, action)
        res = await c.delete(f"/api/v1/conversations/{cid}", headers=await staff(c))
        assert res.status_code == 409 and "Reconcile" in res.json()["detail"]
    with pytest.raises(UnresolvedActions):
        await delete_tenant(OWNER_URL, "acme")
    assert await sql(owner, "SELECT 1 FROM tenants WHERE slug = 'acme'")


async def test_deleting_a_tenant_removes_checkpoints_and_sandbox_data(
    owner: AsyncEngine,
) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        await propose(c, headers, cid, CANCEL)
        other, other_cid = await verified_chat(c, "carol@example.com", "globex")
        await say(c, other, other_cid, "hello")
    ids = {r.slug: str(r.id) for r in await sql(owner, "SELECT id, slug FROM tenants")}
    assert await checkpoint_rows(owner, ids["acme"]) > 0
    kept = await checkpoint_rows(owner, ids["globex"])
    assert await delete_tenant(OWNER_URL, "acme") is True
    assert await delete_tenant(OWNER_URL, "acme") is False
    assert await checkpoint_rows(owner, ids["acme"]) == 0
    assert await checkpoint_rows(owner, ids["globex"]) == kept > 0
    for table in ["sb_customers", "sb_orders", "sb_outbox", "sb_idempotency"]:
        rows = await sql(
            owner,
            f"SELECT 1 FROM sandbox.{table} WHERE tenant_id = CAST(:t AS uuid)",  # noqa: S608
            t=ids["acme"],
        )
        assert rows == [], table


# ---- retention ---------------------------------------------------------------------------
async def test_retention_purges_finished_work_and_keeps_pending_work(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        await propose(c, headers, cid, CANCEL)  # pending: must survive
        done_headers, done_cid = await verified_chat(c)
        ticket = "Please open a support ticket about order #A-1003"
        await say(c, done_headers, done_cid, ticket)
    assert await checkpoint_rows(owner, f"{done_cid}:action-") > 0
    assert await purge() == 0  # nothing is 24 hours old yet
    assert await purge(checkpoint_retention_hours=0) > 0
    assert await checkpoint_rows(owner, done_cid) == 0
    pending = await checkpoint_rows(owner, f"{cid}:action-")
    assert pending > 0 and await checkpoint_rows(owner) == pending


async def test_retention_expires_requests_nobody_ever_answered(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        await purge(checkpoint_retention_hours=0)
        [row] = await sql(owner, "SELECT state FROM actions")
        assert row.state == "awaiting_confirmation"  # still in date: kept
        await sql(owner, "UPDATE actions SET expires_at = now() - interval '1 minute'")
        await purge(checkpoint_retention_hours=0)
        [row] = await sql(owner, "SELECT state, error_code, send_count FROM actions")
        assert (row.state, row.error_code, row.send_count) == ("rejected", "expired", 0)
        [last] = await sql(
            owner, "SELECT from_state, actor_id FROM action_transitions ORDER BY id DESC LIMIT 1"
        )
        assert (last.from_state, last.actor_id) == ("awaiting_confirmation", "retention")
        await purge(checkpoint_retention_hours=0)  # now final, so it ages out
        assert await checkpoint_rows(owner, f"{cid}:action-") == 0
        late = await confirm(c, headers, action)
        assert late.status_code == 409
    assert await effects(owner, "cancel") == 0


async def test_retention_never_closes_an_uncertain_action(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        await fault(c, "cancel", "http_500")
        await confirm(c, headers, action)
    await sql(owner, "UPDATE actions SET expires_at = now() - interval '1 day'")
    await purge(checkpoint_retention_hours=0, checkpoint_stale_hours=0)
    [row] = await sql(owner, "SELECT state FROM actions")
    assert row.state == "unknown_outcome"


async def test_retention_removes_orphans_and_abandons_stale_runs(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        await say(c, headers, cid, "hello")
    await sql(
        owner,
        "UPDATE agent_runs SET status = 'interrupted', finished_at = NULL, "
        "lease_owner = NULL, lease_expires_at = NULL, created_at = now() - interval '8 days'",
    )
    orphan = "00000000-0000-0000-0000-000000000000:gone:turn"
    await sql(
        owner,
        "INSERT INTO lg.checkpoints (thread_id, checkpoint_ns, checkpoint_id, checkpoint, "
        "metadata) VALUES (:t, '', 'x', '{}', '{}')",
        t=orphan,
    )
    assert await purge() == 1  # the orphan goes at once
    assert await checkpoint_rows(owner, "gone") == 0
    [run] = await sql(owner, "SELECT status FROM agent_runs")
    assert run.status == "abandoned"  # can no longer be resumed ...
    assert await purge(checkpoint_retention_hours=0) == 1  # ... and ages out normally
    assert await checkpoint_rows(owner) == 0


@pytest.mark.parametrize(
    ("url", "query"),
    [
        (APP_URL, "SELECT purge_checkpoints(interval '0', interval '0', 10)"),
        (APP_URL, "SELECT delete_checkpoints('')"),
        (WORKER_URL, "SELECT delete_checkpoints('')"),
        (WORKER_URL, "SELECT * FROM lg.checkpoints"),
        (WORKER_URL, "SELECT * FROM actions"),
    ],
)
async def test_roles_cannot_abuse_checkpoint_functions(
    owner: AsyncEngine, url: str, query: str
) -> None:
    engine = create_async_engine(url)
    try:
        with pytest.raises(DBAPIError, match="permission denied"):
            async with engine.begin() as conn:
                await conn.execute(text(query))
    finally:
        await engine.dispose()


async def test_purge_refuses_nonsense_windows(owner: AsyncEngine) -> None:
    engine = create_async_engine(WORKER_URL)
    try:
        with pytest.raises(DBAPIError, match="invalid retention"):
            async with engine.begin() as conn:
                await conn.execute(
                    text("SELECT purge_checkpoints(interval '-1 hour', interval '1 hour', 10)")
                )
    finally:
        await engine.dispose()


# ---- quota protection --------------------------------------------------------------------
@pytest.mark.parametrize(
    "limits",
    [
        {"rate_turns_per_session_per_minute": 2},
        {"rate_turns_per_tenant_per_minute": 2},
        {"rate_turns_per_tenant_per_day": 2},
    ],
)
async def test_turn_limits_stop_model_calls_and_store_nothing(
    owner: AsyncEngine, limits: dict[str, int]
) -> None:
    async with agents(**limits) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        for _ in range(2):
            assert (await chat(c, headers, cid, "hello")).status_code == 201
        res = await chat(c, headers, cid, "hello")
    assert res.status_code == 429 and int(res.headers["retry-after"]) > 0
    assert len(await sql(owner, "SELECT 1 FROM messages WHERE role = 'customer'")) == 2


async def test_new_sessions_do_not_get_around_the_tenant_limit(owner: AsyncEngine) -> None:
    async with agents(rate_turns_per_tenant_per_minute=3) as c:

        async def one() -> int:
            headers = await customer(c)
            cid = await new_conversation(c, headers)
            return (await chat(c, headers, cid, "hello")).status_code

        codes = await asyncio.gather(*(one() for _ in range(8)))
    assert sorted(codes) == [201] * 3 + [429] * 5


async def test_session_creation_is_limited() -> None:
    async with agents(rate_sessions_per_tenant_per_hour=2) as c:
        await customer(c)
        await customer(c)
        res = await c.post("/api/v1/public/sessions", json={"widget_public_key": "wk_demo_acme"})
    assert res.status_code == 429


# ---- configuration -----------------------------------------------------------------------
def test_unsafe_commerce_configuration_is_refused() -> None:
    with pytest.raises(ValidationError):
        Settings(sandbox_service_secret="short")
    with pytest.raises(ValidationError, match="SANDBOX commerce integration is refused"):
        Settings(
            env="production", auth_mode="clerk", crawl_test_hosts="",
            clerk_issuer="https://clerk.example.org", clerk_jwks_url="https://clerk.example.org/j",
            clerk_authorized_parties="https://app.example.org", cors_origins="https://app.example.org",
        )  # fmt: skip
    with pytest.raises(ValidationError):
        Settings(action_exec_lease_seconds=1)


async def test_sandbox_controls_are_absent_in_production() -> None:
    from sandbox.main import SandboxSettings
    from sandbox.main import create_app as create_sandbox

    app = create_sandbox(SandboxSettings(env="production"))
    paths = set(app.openapi()["paths"])
    assert not any(p.startswith("/test-controls") for p in paths)
    assert any(p.startswith("/orders") for p in paths)


async def test_the_tenant_id_type_is_not_taken_from_the_browser() -> None:
    async with agents() as c:
        headers = await customer(c)
        res = await c.post(
            "/api/v1/public/verify/start",
            headers=headers,
            json={"email": "alice@example.com", "tenant_id": str(UUID(int=0))},
        )
    assert res.status_code == 422
