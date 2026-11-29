"""Create the restricted API, worker, crawl-runner and SANDBOX roles (idempotent, owner)."""

import asyncio
import os
import re

import asyncpg  # type: ignore[import-untyped]

APP_ROLE = "escalyn_app"
WORKER_ROLE = "escalyn_worker"
SANDBOX_ROLE = "escalyn_sandbox"  # owns no tables; can touch only schema `sandbox`
# Phase 8B closeout: the crawl runner. Grants (migration 0009) cover only the crawl tables and
# creating internal documents; its password lives in a Docker secret file, not in .env.
CRAWL_ROLE = "escalyn_crawl"


async def ensure_role(owner_dsn: str, role: str, password: str) -> None:
    # Role DDL cannot use bind parameters, so the password is restricted to a safe alphabet.
    if role not in (APP_ROLE, WORKER_ROLE, SANDBOX_ROLE, CRAWL_ROLE):
        raise ValueError("Unknown role")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{8,128}", password):
        raise ValueError("Role passwords must be 8-128 chars of A-Z a-z 0-9 _ -")
    conn = await asyncpg.connect(owner_dsn.replace("+asyncpg", ""))
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
        verb = "ALTER" if exists else "CREATE"
        await conn.execute(
            f"{verb} ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            f"NOBYPASSRLS PASSWORD '{password}'"
        )
    finally:
        await conn.close()


async def main() -> None:
    owner = os.environ["MIGRATION_DATABASE_URL"]
    await ensure_role(owner, APP_ROLE, os.environ["APP_DB_PASSWORD"])
    await ensure_role(owner, WORKER_ROLE, os.environ["WORKER_DB_PASSWORD"])
    await ensure_role(owner, SANDBOX_ROLE, os.environ["SANDBOX_DB_PASSWORD"])
    secret = os.environ.get("CRAWL_DB_PASSWORD_FILE", "")
    if secret:
        from pathlib import Path

        await ensure_role(owner, CRAWL_ROLE, Path(secret).read_text().strip())  # noqa: ASYNC240


if __name__ == "__main__":
    asyncio.run(main())
