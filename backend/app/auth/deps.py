"""FastAPI dependencies that turn a bearer token into an authorized, tenant-scoped principal."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import mcp as mcp_auth
from app.auth import tokens
from app.auth.mcp import McpGrant
from app.config import Settings, get_settings
from app.db import get_db, get_sessionmaker, set_context
from app.models import CustomerSession, Membership, User

Role = Literal["admin", "manager", "operator"]
DB = Annotated[AsyncSession, Depends(get_db, scope="function")]
Config = Annotated[Settings, Depends(get_settings)]
_bearer = HTTPBearer(auto_error=False)
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


def unauthorized() -> HTTPException:
    return HTTPException(401, "Missing or invalid credentials", {"WWW-Authenticate": "Bearer"})


@dataclass(frozen=True)
class Identity:
    user: User
    claims: tokens.StaffClaims | None  # None for an MCP credential
    mcp: McpGrant | None = None


async def _clerk_user(db: AsyncSession, claims: tokens.StaffClaims) -> User:
    query = select(User).where(User.clerk_user_id == claims.clerk_user_id)
    if user := await db.scalar(query):
        return user
    if not claims.email:
        raise HTTPException(403, "Your sign-in token has no verified email claim")
    # Link a pre-invited row by verified email, but never re-link one owned by another account.
    invited = await db.scalar(select(User).where(User.email == claims.email).with_for_update())
    if invited:
        if invited.clerk_user_id not in (None, claims.clerk_user_id):
            raise HTTPException(403, "This email is linked to a different account")
        invited.clerk_user_id = claims.clerk_user_id
        await db.flush()
        return invited
    await db.execute(
        insert(User)
        .values(
            id=uuid4(),
            clerk_user_id=claims.clerk_user_id,
            email=claims.email,
            name=claims.name or claims.email,
            created_at=func.now(),
        )
        .on_conflict_do_nothing()
    )
    if user := await db.scalar(query):
        return user
    raise unauthorized()


async def get_identity(request: Request, db: DB, settings: Config, credentials: Bearer) -> Identity:
    """Staff JWT, or a scoped MCP credential accepted ONLY on routes listed in
    `mcp_auth.MCP_ROUTES` for a scope it holds (deny by default; see app/auth/mcp.py)."""
    if credentials is None:
        raise unauthorized()
    if mcp_auth.is_mcp_secret(credentials.credentials):
        grant = await mcp_auth.authenticate(
            request, db, credentials.credentials, settings, get_sessionmaker()
        )
        mcp_user = await db.get(User, grant.user_id)
        if mcp_user is None:
            raise unauthorized()
        await set_context(db, user_id=mcp_user.id)
        return Identity(mcp_user, None, grant)
    try:
        claims = await tokens.decode_staff_token(credentials.credentials, settings)
    except tokens.InvalidToken:
        raise unauthorized() from None
    user = (
        await _clerk_user(db, claims)
        if claims.clerk_user_id
        else await db.get(User, claims.user_id)
    )
    if user is None:
        raise unauthorized()
    await set_context(db, user_id=user.id)
    return Identity(user, claims)


CurrentIdentity = Annotated[Identity, Depends(get_identity)]


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    tenant_id: UUID
    role: Role  # always the CURRENT membership role, also for MCP credentials
    mcp: McpGrant | None = None


async def get_principal(
    db: DB, identity: CurrentIdentity, x_tenant_id: Annotated[UUID | None, Header()] = None
) -> Principal:
    """X-Tenant-Id only *selects* a tenant; access is granted solely by a membership row."""
    tenant_id = x_tenant_id
    if identity.mcp is not None:
        # The credential's own tenant; a client-supplied tenant is never trusted.
        if x_tenant_id is not None and x_tenant_id != identity.mcp.tenant_id:
            raise HTTPException(403, "No access to this organization")
        tenant_id = identity.mcp.tenant_id
    elif identity.claims and identity.claims.clerk_org_id:
        org_tenant = await db.scalar(select(func.resolve_clerk_org(identity.claims.clerk_org_id)))
        if org_tenant is None or (x_tenant_id and x_tenant_id != org_tenant):
            raise HTTPException(403, "No access to this organization")
        tenant_id = org_tenant
    if tenant_id is None:
        raise HTTPException(400, "X-Tenant-Id header is required")
    membership = await db.scalar(
        select(Membership).where(
            Membership.tenant_id == tenant_id, Membership.user_id == identity.user.id
        )
    )
    if membership is None:
        raise HTTPException(403, "No access to this organization")
    # Drop user context so the "own memberships across tenants" policy no longer applies.
    await set_context(db, tenant_id=tenant_id, audience="staff")
    role: Role = membership.role  # type: ignore[assignment]
    return Principal(identity.user.id, tenant_id, role, identity.mcp)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def require_role(*roles: Role) -> Callable[[Principal], Awaitable[Principal]]:
    async def check(principal: CurrentPrincipal) -> Principal:
        if principal.role not in roles:
            raise HTTPException(403, "Your role does not allow this action")
        return principal

    return check


@dataclass(frozen=True)
class CustomerPrincipal:
    tenant_id: UUID
    session_id: UUID
    customer_id: UUID | None
    verified: bool


async def get_customer(db: DB, settings: Config, credentials: Bearer) -> CustomerPrincipal:
    if credentials is None:
        raise unauthorized()
    try:
        session_id, tenant_id = tokens.decode_customer_token(credentials.credentials, settings)
    except tokens.InvalidToken:
        raise unauthorized() from None
    await set_context(db, tenant_id=tenant_id)
    session = await db.get(CustomerSession, session_id)
    if (
        session is None
        or session.revoked_at is not None
        or session.expires_at <= datetime.now(UTC)
        or session.token_hash != tokens.token_hash(credentials.credentials)
    ):
        raise unauthorized()
    # Verification expires: it also gates cross-session access to a customer's conversations.
    verified = bool(
        session.verified and session.verified_until and session.verified_until > datetime.now(UTC)
    )
    return CustomerPrincipal(tenant_id, session.id, session.customer_id, verified)


CurrentCustomer = Annotated[CustomerPrincipal, Depends(get_customer)]
