"""Tests run against a real Postgres, with the API connected as the restricted app role.

TEST_OWNER_DATABASE_URL must be an owner/superuser URL for a throwaway database whose name
ends in `_test`. The database is wiped on every run.
"""

import asyncio
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

OWNER_URL = os.environ.get(
    "TEST_OWNER_DATABASE_URL",
    "postgresql+asyncpg://escalyn:escalyn_local@localhost:5432/escalyn_test",
)
APP_PASSWORD = "app_test_password"
if not (make_url(OWNER_URL).database or "").endswith("_test"):
    raise RuntimeError("Refusing to run: test database name must end in _test")
APP_URL = (
    make_url(OWNER_URL)
    .set(username="escalyn_app", password=APP_PASSWORD)
    .render_as_string(hide_password=False)
)
WORKER_URL = (
    make_url(OWNER_URL)
    .set(username="escalyn_worker", password=APP_PASSWORD)
    .render_as_string(hide_password=False)
)
CRAWL_URL = (
    make_url(OWNER_URL)
    .set(username="escalyn_crawl", password=APP_PASSWORD)
    .render_as_string(hide_password=False)
)
SANDBOX_URL = (
    make_url(OWNER_URL)
    .set(username="escalyn_sandbox", password=APP_PASSWORD)
    .render_as_string(hide_password=False)
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# This module can be imported twice (as `conftest` and `tests.conftest`): pick one port.
SANDBOX_PORT = int(os.environ.setdefault("TEST_SANDBOX_PORT", str(_free_port())))
os.environ.update(
    ENV="test",
    # The sandbox commerce service runs as a real HTTP server, so timeouts are real.
    COMMERCE_BASE_URL=f"http://127.0.0.1:{SANDBOX_PORT}",
    SANDBOX_DATABASE_URL=SANDBOX_URL,
    SANDBOX_SERVICE_SECRET="test-sandbox-secret-0123456789-0123456789",
    COMMERCE_TIMEOUT_SECONDS="1",
    COMMERCE_CONNECT_TIMEOUT_SECONDS="1",
    ACTION_EXEC_LEASE_SECONDS="5",
    # Quota limits are tested explicitly; elsewhere they stay out of the way.
    RATE_TURNS_PER_SESSION_PER_MINUTE="1000",
    RATE_TURNS_PER_TENANT_PER_MINUTE="1000",
    RATE_TURNS_PER_TENANT_PER_DAY="10000",
    RATE_MESSAGES_PER_SESSION_PER_MINUTE="1000",
    RATE_CONVERSATIONS_PER_SESSION_PER_HOUR="1000",
    SSE_POLL_SECONDS="0.05",
    LLM_PROVIDER="mock",  # deterministic simulation: no test calls a real model
    # A developer's .env (read by Settings) must never leak a real provider into tests.
    # Process environment variables take precedence over env files.
    GROQ_API_KEY="",
    LLM_MODEL="",
    AGENT_MODE="multi",
    EMBEDDING_PROVIDER="hash",  # deterministic simulation; the real model is checked separately
    WORKER_DATABASE_URL=WORKER_URL,
    AUTH_MODE="dev",
    DATABASE_URL=APP_URL,
    MIGRATION_DATABASE_URL=OWNER_URL,
    DEV_AUTH_SECRET="test-dev-secret-0123456789-0123456789",
    CUSTOMER_TOKEN_SECRET="test-customer-secret-0123456789-012345",
    LOG_LEVEL="WARNING",
    # Website ingestion against local fixtures only (tests/crawl_fixtures.py): the crawler RPC
    # is replaced in-process, and the fixture host name is allowed for the test run only.
    CRAWLER_RPC_URL="http://crawler.invalid:8200",
    CRAWL_TEST_HOSTS="site.fixture,other.fixture",
    CRAWLER_TEST_HOSTS="site.fixture,other.fixture",
    CRAWL_DELAY_SECONDS="0",
    # Voice (Phase 8C): tests replace the transport with the in-process speech app.
    SPEECH_RPC_URL="http://speech.invalid:8300",
)

import uvicorn  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.bootstrap_db import (  # noqa: E402
    APP_ROLE,
    CRAWL_ROLE,
    SANDBOX_ROLE,
    WORKER_ROLE,
    ensure_role,
)
from app.main import create_app  # noqa: E402
from app.seed import seed  # noqa: E402
from app.setup_checkpoints import setup as setup_checkpoints  # noqa: E402
from sandbox.main import create_app as create_sandbox  # noqa: E402
from sandbox.schema import TABLES as SANDBOX_TABLES  # noqa: E402
from sandbox.schema import setup as setup_sandbox  # noqa: E402
from sandbox.seed import seed as seed_sandbox  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent


def alembic(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, check=True)


@pytest.fixture(scope="session")
async def owner() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(OWNER_URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.execute(text("DROP SCHEMA IF EXISTS lg CASCADE"))
        await conn.execute(text("DROP SCHEMA IF EXISTS sandbox CASCADE"))
    await ensure_role(OWNER_URL, APP_ROLE, APP_PASSWORD)
    await ensure_role(OWNER_URL, WORKER_ROLE, APP_PASSWORD)
    await ensure_role(OWNER_URL, CRAWL_ROLE, APP_PASSWORD)
    await asyncio.to_thread(alembic, "upgrade", "head")
    await setup_checkpoints(OWNER_URL)
    await ensure_role(OWNER_URL, SANDBOX_ROLE, APP_PASSWORD)
    await setup_sandbox(OWNER_URL)
    yield engine
    await engine.dispose()


@pytest.fixture(autouse=True)
async def data(owner: AsyncEngine) -> None:
    async with owner.begin() as conn:
        await conn.execute(text("TRUNCATE tenants, users CASCADE"))
        # Checkpoint tables belong to LangGraph and have no foreign key to tenants.
        await conn.execute(
            text("TRUNCATE lg.checkpoints, lg.checkpoint_blobs, lg.checkpoint_writes")
        )
    await seed(OWNER_URL)
    async with owner.begin() as conn:  # tenant ids change every test: clear leftovers too
        names = ", ".join(f"sandbox.{t}" for t in SANDBOX_TABLES)
        await conn.execute(text(f"TRUNCATE {names} CASCADE"))
    await seed_sandbox(OWNER_URL)


@pytest.fixture(scope="session", autouse=True)
def sandbox_server(owner: AsyncEngine) -> Iterator[str]:
    server = uvicorn.Server(
        uvicorn.Config(
            create_sandbox(),
            host="127.0.0.1",
            port=SANDBOX_PORT,
            log_level="warning",
            lifespan="on",
        )  # fmt: skip
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, "sandbox server did not start"
    yield f"http://127.0.0.1:{SANDBOX_PORT}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
async def client(owner: AsyncEngine) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        yield c
