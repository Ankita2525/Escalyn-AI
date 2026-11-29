"""Scoped credentials for the local MCP server (Phase 8A).

Security model:
- A credential is a random secret shown once; only its SHA-256 hash is stored. It belongs to
  one tenant and one issuing user and carries a fixed set of scopes from its profile.
- The backend, not the MCP server, decides what a credential may do. `MCP_ROUTES` is an
  explicit allow-list of (method, route) -> scope. Every route that is not listed, including any
  added in the future, refuses MCP credentials. This holds for direct HTTP calls too.
- The effective permission is the intersection of the route's scope, the credential's scopes
  and the issuing user's CURRENT membership role, which the existing route dependencies check on
  every request. Removing the membership deletes the credential (database cascade).
- Nothing the client sends (tenant header, role, identity, any marker header) is trusted.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import structlog
from fastapi import HTTPException, Request
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import set_context
from app.models import AuditLog, McpCredential

log = structlog.get_logger()

PREFIX = "esk_mcp_"
Profile = Literal["staff-read", "staff-ops"]

READ_SCOPES = frozenset({
    "knowledge:read", "inbox:read", "orders:read", "actions:read", "traces:read",
    "analytics:read",
})  # fmt: skip
OPS_SCOPES = frozenset({"notes:write", "drafts:write", "inbox:assign", "inbox:priority"})
PROFILES: dict[str, frozenset[str]] = {
    "staff-read": READ_SCOPES,
    "staff-ops": READ_SCOPES | OPS_SCOPES,
}
SESSION = "session"  # granted to every valid credential: describes itself, nothing more

V1 = "app.api.v1"
# Deny by default: ONLY these endpoints accept an MCP credential, each with one required scope.
# Keyed by HTTP method + the endpoint FUNCTION (module.qualname), not by a path string, so a
# route cannot be matched by accident (paths are relative to router prefixes at match time).
# The full path is for documentation and audit; tests check it against the real API.
MCP_ROUTES: dict[tuple[str, str], tuple[str, str]] = {
    ("GET", f"{V1}.mcp.whoami"): (SESSION, "/api/v1/mcp/whoami"),
    ("POST", f"{V1}.knowledge.search"): ("knowledge:read", "/api/v1/knowledge/search"),
    ("GET", f"{V1}.inbox.inbox"): ("inbox:read", "/api/v1/inbox"),
    ("GET", f"{V1}.inbox.inbox_detail"): ("inbox:read", "/api/v1/inbox/{conversation_id}"),
    ("GET", f"{V1}.inbox.related_orders"): (
        "orders:read", "/api/v1/inbox/{conversation_id}/orders",
    ),
    ("GET", f"{V1}.actions.list_actions"): ("actions:read", "/api/v1/actions"),
    ("GET", f"{V1}.actions.action_detail"): ("actions:read", "/api/v1/actions/{action_id}"),
    ("GET", f"{V1}.approvals.queue"): ("actions:read", "/api/v1/approvals"),
    ("GET", f"{V1}.conversations.list_runs"): ("traces:read", "/api/v1/runs"),
    ("GET", f"{V1}.conversations.run_detail"): ("traces:read", "/api/v1/runs/{run_id}"),
    ("GET", f"{V1}.analytics.analytics"): ("analytics:read", "/api/v1/analytics"),
    ("POST", f"{V1}.inbox.add_note"): ("notes:write", "/api/v1/inbox/{conversation_id}/notes"),
    ("POST", f"{V1}.inbox.ask_copilot"): (
        "drafts:write", "/api/v1/inbox/{conversation_id}/copilot",
    ),
    ("GET", f"{V1}.inbox.assignees"): ("inbox:assign", "/api/v1/assignees"),
    ("POST", f"{V1}.inbox.assign"): (
        "inbox:assign", "/api/v1/conversations/{conversation_id}/assign",
    ),
    ("PATCH", f"{V1}.inbox.set_priority"): (
        "inbox:priority", "/api/v1/conversations/{conversation_id}/priority",
    ),
}  # fmt: skip


# What the API itself withholds from MCP credentials (applied in the endpoints, so it holds
# for direct HTTP calls too, not only for the MCP adapter's own output filters).
WITHHELD = "[withheld: verified account data; open the Escalyn dashboard to view]"


def mask_text(value: Any) -> Any:
    """Strings masked (emails, phone numbers, tokens, order and tracking numbers); nested
    dicts and lists walked; other values unchanged."""
    from app.redaction import redact_text

    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: mask_text(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_text(v) for v in value]
    return value


@dataclass(frozen=True)
class McpGrant:
    credential_id: UUID
    tenant_id: UUID
    user_id: UUID
    profile: str
    scopes: frozenset[str]
    expires_at: datetime


def new_secret() -> str:
    return PREFIX + secrets.token_urlsafe(32)  # 256 bits of randomness


def secret_hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def display_prefix(secret: str) -> str:
    return secret[: len(PREFIX) + 4]


def is_mcp_secret(token: str) -> bool:
    return token.startswith(PREFIX)


def endpoint_id(endpoint: object) -> str:
    return f"{getattr(endpoint, '__module__', '?')}.{getattr(endpoint, '__qualname__', '?')}"


def route_scope(request: Request | None) -> tuple[str, str | None]:
    """(label for the audit trail, required scope) for the matched endpoint; None = refused."""
    if request is None:  # a caller that does not pass the request is never MCP-accessible
        return "unknown", None
    endpoint = request.scope.get("endpoint")
    entry = MCP_ROUTES.get((request.method, endpoint_id(endpoint))) if endpoint else None
    if entry is None:
        route = request.scope.get("route")
        return f"{request.method} {getattr(route, 'path', '?')}", None
    return f"{request.method} {entry[1]}", entry[0]


def _unauthorized() -> HTTPException:
    return HTTPException(401, "Missing or invalid credentials", {"WWW-Authenticate": "Bearer"})


async def _record(
    sessions: async_sessionmaker[AsyncSession],
    grant: McpGrant,
    settings: Settings,
    label: str,
    required: str | None,
    refusal: tuple[int, str, str] | None,
) -> tuple[int, str, str] | None:
    """One audit row per request, in its own transaction (so refusals are kept even though the
    request's own transaction rolls back). Usable credentials are also counted against the
    per-minute limit here. Returns the final refusal, if any."""
    async with sessions() as db, db.begin():
        await set_context(db, tenant_id=grant.tenant_id, audience="staff")
        if refusal is None or refusal[1] in {"endpoint_not_allowed", "scope_missing"}:
            now = datetime.now(UTC)
            row = await db.get(McpCredential, grant.credential_id, with_for_update=True)
            if row is not None:
                fresh = row.window_started_at and row.window_started_at > now - timedelta(minutes=1)
                count = row.window_count + 1 if fresh else 1
                await db.execute(
                    update(McpCredential)
                    .where(McpCredential.id == grant.credential_id)
                    .values(
                        last_used_at=now, window_count=count,
                        window_started_at=row.window_started_at if fresh else now,
                    )
                )  # fmt: skip
                if count > settings.mcp_rate_limit_per_minute:
                    refusal = (429, "rate_limited", "Too many requests for this MCP credential")
        detail: dict[str, object] = {"credential_id": str(grant.credential_id), "route": label}
        if required:
            detail["scope"] = required
        if refusal:
            detail["reason"] = refusal[1]
        db.add(
            AuditLog(
                tenant_id=grant.tenant_id, actor_type="user", actor_id=str(grant.user_id),
                action="mcp.denied" if refusal else "mcp.request",
                target=f"mcp_credential:{grant.credential_id}", detail=detail,
            )
        )  # fmt: skip
    return refusal


async def authenticate(
    request: Request | None,
    db: AsyncSession,
    secret: str,
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
) -> McpGrant:
    row = (
        await db.execute(
            text("SELECT * FROM resolve_mcp_credential(:h)"), {"h": secret_hash(secret)}
        )
    ).first()
    if row is None:
        log.info("mcp_auth_refused", reason="unknown_credential")  # never the secret
        raise _unauthorized()
    grant = McpGrant(
        row.id, row.tenant_id, row.user_id, row.profile, frozenset(row.scopes), row.expires_at
    )
    label, required = route_scope(request)
    refusal: tuple[int, str, str] | None = None
    if row.revoked_at is not None:
        refusal = (401, "revoked", "This MCP credential was revoked")
    elif row.expires_at <= datetime.now(UTC):
        refusal = (401, "expired", "This MCP credential has expired")
    elif required is None:
        refusal = (403, "endpoint_not_allowed", "Not available to MCP credentials")
    elif required != SESSION and required not in grant.scopes:
        refusal = (403, "scope_missing", "This MCP credential lacks the required scope")
    refusal = await _record(sessions, grant, settings, label, required, refusal)
    if refusal is not None:
        raise HTTPException(refusal[0], refusal[2])
    return grant
