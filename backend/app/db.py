"""Database access. Every request runs in one transaction; tenant context is transaction-local."""

from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


Audience = Literal["staff", "public"]


async def set_context(
    db: AsyncSession,
    *,
    tenant_id: UUID | None = None,
    user_id: UUID | None = None,
    audience: Audience = "public",
) -> None:
    """Set the RLS variables. is_local=true: they vanish at COMMIT/ROLLBACK, so a pooled
    connection can never leak one request's tenant into the next."""
    # `audience` defaults to the least privileged value: internal knowledge stays hidden
    # unless an authenticated staff path (or the worker) asks for it.
    await db.execute(
        text(
            "SELECT set_config('app.tenant_id', :tenant, true), "
            "set_config('app.user_id', :user, true), "
            "set_config('app.audience', :audience, true)"
        ),
        {"tenant": str(tenant_id or ""), "user": str(user_id or ""), "audience": audience},
    )


async def get_db() -> AsyncIterator[AsyncSession]:
    """Use with Depends(get_db, scope="function"): commit happens before the response is sent."""
    async with get_sessionmaker()() as session, session.begin():
        yield session


async def assert_safe_db_role(engine: AsyncEngine | None = None) -> None:
    """Refuse to start with a role that would silently bypass row-level security."""
    async with (engine or get_engine()).connect() as conn:
        unsafe = await conn.scalar(
            text(
                "SELECT r.rolsuper OR r.rolbypassrls OR EXISTS ("
                "  SELECT 1 FROM pg_tables t WHERE t.schemaname = 'public'"
                "  AND pg_has_role(r.rolname, t.tableowner, 'MEMBER'))"
                " FROM pg_roles r WHERE r.rolname = current_user"
            )
        )
    if unsafe:
        raise RuntimeError(
            "Database URL uses a superuser, BYPASSRLS or table-owner role. Use a restricted role."
        )
