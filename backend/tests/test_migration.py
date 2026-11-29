"""Upgrade a database that holds Phase 3 data. Uses its own throwaway database."""

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.setup_checkpoints import setup as setup_checkpoints
from sandbox.schema import setup as setup_sandbox
from tests.conftest import OWNER_URL

BACKEND = Path(__file__).resolve().parent.parent
NAME = "escalyn_migration_test"
URL = make_url(OWNER_URL).set(database=NAME).render_as_string(hide_password=False)


def alembic(*args: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND, check=True,
        env={**os.environ, "MIGRATION_DATABASE_URL": URL},
    )  # fmt: skip


async def test_phase3_data_survives_upgrade_downgrade_and_upgrade(owner: AsyncEngine) -> None:
    admin = create_async_engine(OWNER_URL, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)"))
        await conn.execute(text(f"CREATE DATABASE {NAME}"))
    engine = create_async_engine(URL)
    ids = {k: str(uuid4()) for k in ["tenant", "session", "conversation", "message", "run"]}
    try:
        alembic("upgrade", "0003")
        await setup_checkpoints(URL)
        async with engine.begin() as conn:
            for statement in [
                "INSERT INTO tenants (id, name, slug, widget_public_key) "
                "VALUES (:tenant, 'Old', 'old', 'wk_old')",
                "INSERT INTO customer_sessions (id, tenant_id, token_hash, expires_at) "
                "VALUES (:session, :tenant, 'h', now() + interval '1 day')",
                "INSERT INTO conversations (id, tenant_id, session_id) "
                "VALUES (:conversation, :tenant, :session)",
                "INSERT INTO messages (id, tenant_id, conversation_id, role, content, turn_id) "
                "VALUES (:message, :tenant, :conversation, 'customer', 'kept', :message)",
            ]:
                await conn.execute(text(statement), ids)
        snapshot = "SELECT content FROM messages"
        for target in ["head", "0003", "head"]:
            alembic("downgrade" if target == "0003" else "upgrade", target)
            async with engine.connect() as conn:
                assert (await conn.execute(text(snapshot))).scalars().all() == ["kept"], target
        await setup_checkpoints(URL)  # idempotent after upgrade
        await setup_sandbox(URL)
        await setup_sandbox(URL)
        async with engine.connect() as conn:
            row = (
                await conn.execute(text("SELECT ownership_epoch, owner_type FROM conversations"))
            ).one()
            assert (row.ownership_epoch, row.owner_type) == (0, "ai")
            assert await conn.scalar(text("SELECT sensitive FROM messages")) is False
            unprotected = await conn.scalar(
                text(
                    "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = "
                    "c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r' AND "
                    "c.relname NOT IN ('alembic_version', 'users') AND NOT c.relrowsecurity"
                )
            )
            assert unprotected == 0
    finally:
        await engine.dispose()
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)"))
        await admin.dispose()


async def test_phase5_database_upgrades_to_phase6_without_losing_rows(owner: AsyncEngine) -> None:
    admin = create_async_engine(OWNER_URL, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)"))
        await conn.execute(text(f"CREATE DATABASE {NAME}"))
    engine = create_async_engine(URL)
    ids = {k: str(uuid4()) for k in ["tenant", "session", "conversation", "message"]}
    counts = (
        "SELECT (SELECT count(*) FROM tenants), (SELECT count(*) FROM conversations), "
        "(SELECT string_agg(content, ',') FROM messages)"
    )
    try:
        alembic("upgrade", "0005")
        async with engine.begin() as conn:
            for statement in [
                "INSERT INTO tenants (id, name, slug, widget_public_key) "
                "VALUES (:tenant, 'Old', 'old', 'wk_old')",
                "INSERT INTO customer_sessions (id, tenant_id, token_hash, expires_at) "
                "VALUES (:session, :tenant, 'h', now() + interval '1 day')",
                "INSERT INTO conversations (id, tenant_id, session_id) "
                "VALUES (:conversation, :tenant, :session)",
                "INSERT INTO messages (id, tenant_id, conversation_id, role, content, turn_id) "
                "VALUES (:message, :tenant, :conversation, 'customer', 'kept', :message)",
            ]:
                await conn.execute(text(statement), ids)
        for command, target in [("upgrade", "head"), ("downgrade", "0005"), ("upgrade", "head")]:
            alembic(command, target)
            async with engine.connect() as conn:
                assert tuple((await conn.execute(text(counts))).one()) == (1, 1, "kept"), target
        async with engine.connect() as conn:
            assert await conn.scalar(
                text("SELECT relrowsecurity FROM pg_class WHERE relname = 'eval_runs'")
            )
            writable = text("SELECT has_table_privilege('escalyn_app', 'eval_runs', :p)")
            assert await conn.scalar(writable, {"p": "SELECT"}) is True
            assert await conn.scalar(writable, {"p": "INSERT"}) is False
    finally:
        await engine.dispose()
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)"))
        await admin.dispose()
