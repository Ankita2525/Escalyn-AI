"""Token signing and verification: dev staff JWTs, customer tokens, Clerk session JWTs."""

import asyncio
import hashlib
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from uuid import UUID, uuid4

import jwt

from app.config import Settings

ISSUER = "escalyn"
STAFF_AUD = "escalyn:staff-dev"
CUSTOMER_AUD = "escalyn:customer"


class InvalidToken(Exception):
    pass


@dataclass(frozen=True)
class StaffClaims:
    user_id: UUID | None = None  # dev mode
    clerk_user_id: str | None = None
    clerk_org_id: str | None = None
    clerk_org_role: str | None = None
    email: str | None = None  # Clerk: only set when the token says it is verified
    name: str | None = None


def _sign(claims: dict[str, Any], secret: str, ttl: int) -> str:
    now = int(time.time())
    payload = {**claims, "iss": ISSUER, "iat": now, "exp": now + ttl, "jti": uuid4().hex}
    return jwt.encode(payload, secret, algorithm="HS256")


def _decode_hs256(token: str, secret: str, audience: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience=audience,
            issuer=ISSUER,
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidToken(str(exc)) from exc


def issue_dev_staff_token(user_id: UUID, settings: Settings) -> str:
    return _sign(
        {"sub": str(user_id), "aud": STAFF_AUD},
        settings.dev_auth_secret.get_secret_value(),
        settings.staff_token_ttl_seconds,
    )


def issue_customer_token(session_id: UUID, tenant_id: UUID, settings: Settings) -> str:
    # Identity only. Verification status is always read from the database, never from the token.
    return _sign(
        {"sub": str(session_id), "tid": str(tenant_id), "aud": CUSTOMER_AUD},
        settings.customer_token_secret.get_secret_value(),
        settings.customer_token_ttl_seconds,
    )


def decode_customer_token(token: str, settings: Settings) -> tuple[UUID, UUID]:
    claims = _decode_hs256(token, settings.customer_token_secret.get_secret_value(), CUSTOMER_AUD)
    try:
        return UUID(claims["sub"]), UUID(claims["tid"])
    except (KeyError, ValueError) as exc:
        raise InvalidToken("malformed claims") from exc


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@lru_cache
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, timeout=5)


def get_clerk_signing_key(token: str, settings: Settings) -> Any:
    return _jwks_client(settings.clerk_jwks_url).get_signing_key_from_jwt(token).key


def _decode_clerk(token: str, settings: Settings) -> StaffClaims:
    try:
        claims = jwt.decode(
            token,
            get_clerk_signing_key(token, settings),
            algorithms=["RS256"],
            issuer=settings.clerk_issuer,
            options={"require": ["exp", "sub", "iss"], "verify_aud": False},
        )
    except jwt.PyJWTError as exc:
        raise InvalidToken(str(exc)) from exc
    parties = {p.strip() for p in settings.clerk_authorized_parties.split(",")}
    if claims.get("azp") not in parties:
        raise InvalidToken("unauthorized party")
    org = claims.get("o") or {}  # session token v2; v1 uses org_id / org_role
    verified = claims.get("email_verified") is True
    return StaffClaims(
        clerk_user_id=claims["sub"],
        clerk_org_id=org.get("id") or claims.get("org_id"),
        clerk_org_role=org.get("rol") or claims.get("org_role"),
        email=str(claims["email"]).lower() if verified and claims.get("email") else None,
        name=claims.get("name"),
    )


async def decode_staff_token(token: str, settings: Settings) -> StaffClaims:
    """Exactly one verifier is active, chosen by server config, never by the token."""
    if settings.auth_mode == "clerk":
        return await asyncio.to_thread(_decode_clerk, token, settings)  # JWKS fetch is blocking
    claims = _decode_hs256(token, settings.dev_auth_secret.get_secret_value(), STAFF_AUD)
    try:
        return StaffClaims(user_id=UUID(claims["sub"]))
    except ValueError as exc:
        raise InvalidToken("malformed subject") from exc
