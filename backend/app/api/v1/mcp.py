"""Scoped MCP credentials (Phase 8A): issue, list, revoke, and `whoami` for the MCP server.

Issuing, listing and revoking need a normal staff session: these routes are not in
`app.auth.mcp.MCP_ROUTES`, so an MCP credential can never manage credentials. `whoami` is the
only route that REQUIRES an MCP credential. The raw secret is returned exactly once, in the
issue response, and never stored, logged or returned again.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import Field, StringConstraints
from sqlalchemy import func, select

from app.api.v1.schemas import Out, Strict
from app.auth import mcp
from app.auth.deps import DB, Config, CurrentPrincipal
from app.models import McpCredential, Tenant, User
from app.modules.tenancy.service import audit

router = APIRouter(prefix="/mcp", tags=["mcp"])


class CredentialIn(Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    profile: Literal["staff-read", "staff-ops"] = "staff-read"
    expires_in_hours: Annotated[int | None, Field(ge=1)] = None


class CredentialOut(Out):
    id: UUID
    name: str
    profile: str
    scopes: list[str]
    display_prefix: str
    user_id: UUID
    user_name: str | None = None
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime
    status: Literal["active", "expired", "revoked"]


class IssuedOut(Out):
    credential: CredentialOut
    secret: str  # shown once


class WhoAmI(Out):
    credential_id: UUID
    tenant_id: UUID
    tenant_name: str
    user_name: str
    role: str
    profile: str
    scopes: list[str]
    expires_at: datetime


def _status(row: McpCredential) -> Literal["active", "expired", "revoked"]:
    if row.revoked_at is not None:
        return "revoked"
    return "expired" if row.expires_at <= datetime.now(UTC) else "active"


def _out(row: McpCredential, user_name: str | None = None) -> CredentialOut:
    return CredentialOut(
        id=row.id, name=row.name, profile=row.profile, scopes=sorted(row.scopes),
        display_prefix=row.display_prefix, user_id=row.user_id, user_name=user_name,
        expires_at=row.expires_at, revoked_at=row.revoked_at, last_used_at=row.last_used_at,
        created_at=row.created_at, status=_status(row),
    )  # fmt: skip


def _staff_session(principal: CurrentPrincipal) -> None:
    if principal.mcp is not None:  # unreachable (not in MCP_ROUTES); defence in depth
        raise HTTPException(403, "Not available to MCP credentials")


@router.post("/credentials", status_code=201)
async def issue(
    body: CredentialIn, db: DB, principal: CurrentPrincipal, settings: Config, response: Response
) -> IssuedOut:
    _staff_session(principal)
    hours = body.expires_in_hours or settings.mcp_credential_default_hours
    if hours > settings.mcp_credential_max_hours:
        raise HTTPException(422, f"Expiry can be at most {settings.mcp_credential_max_hours} h")
    now = datetime.now(UTC)
    active = await db.scalar(
        select(func.count()).where(
            McpCredential.tenant_id == principal.tenant_id,
            McpCredential.user_id == principal.user_id,
            McpCredential.revoked_at.is_(None),
            McpCredential.expires_at > now,
        )
    )
    if (active or 0) >= settings.mcp_max_active_per_user:
        raise HTTPException(409, "Too many active MCP credentials: revoke one first")
    secret = mcp.new_secret()
    row = McpCredential(
        id=uuid4(), tenant_id=principal.tenant_id, user_id=principal.user_id, name=body.name,
        profile=body.profile, scopes=sorted(mcp.PROFILES[body.profile]),
        secret_hash=mcp.secret_hash(secret), display_prefix=mcp.display_prefix(secret),
        expires_at=now + timedelta(hours=hours), window_count=0, created_at=now,
    )  # fmt: skip
    db.add(row)
    audit(
        db, principal.tenant_id, "user", principal.user_id, "mcp.credential.issued",
        f"mcp_credential:{row.id}",
        {"credential_id": str(row.id), "profile": row.profile, "scopes": row.scopes,
         "expires_at": row.expires_at.isoformat()},
    )  # fmt: skip
    await db.flush()
    response.headers["Cache-Control"] = "no-store"
    return IssuedOut(credential=_out(row), secret=secret)


@router.get("/credentials")
async def list_credentials(db: DB, principal: CurrentPrincipal) -> list[CredentialOut]:
    """Your own credentials; an admin sees every credential in the organization."""
    _staff_session(principal)
    query = (
        select(McpCredential, User.name)
        .join(User, User.id == McpCredential.user_id)
        .where(McpCredential.tenant_id == principal.tenant_id)
        .order_by(McpCredential.created_at.desc())
        .limit(100)
    )
    if principal.role != "admin":
        query = query.where(McpCredential.user_id == principal.user_id)
    return [_out(row, name) for row, name in (await db.execute(query)).all()]


@router.post("/credentials/{credential_id}/revoke")
async def revoke(credential_id: UUID, db: DB, principal: CurrentPrincipal) -> CredentialOut:
    _staff_session(principal)
    row = await db.scalar(
        select(McpCredential)
        .where(McpCredential.id == credential_id, McpCredential.tenant_id == principal.tenant_id)
        .with_for_update()
    )
    if row is None or (principal.role != "admin" and row.user_id != principal.user_id):
        raise HTTPException(404, "Credential not found")
    if row.revoked_at is None:
        row.revoked_at, row.revoked_by = datetime.now(UTC), principal.user_id
        audit(
            db, principal.tenant_id, "user", principal.user_id, "mcp.credential.revoked",
            f"mcp_credential:{row.id}", {"credential_id": str(row.id)},
        )  # fmt: skip
        await db.flush()
    return _out(row)


@router.get("/whoami")
async def whoami(db: DB, principal: CurrentPrincipal) -> WhoAmI:
    """For the MCP server: what this credential may do. Requires an MCP credential."""
    grant = principal.mcp
    if grant is None:
        raise HTTPException(403, "This endpoint requires an MCP credential")
    tenant = await db.get(Tenant, principal.tenant_id)
    user = await db.get(User, principal.user_id)
    assert tenant is not None and user is not None  # noqa: S101
    return WhoAmI(
        credential_id=grant.credential_id, tenant_id=tenant.id, tenant_name=tenant.name,
        user_name=user.name, role=principal.role, profile=grant.profile,
        scopes=sorted(grant.scopes), expires_at=grant.expires_at,
    )  # fmt: skip
