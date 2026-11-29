import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.auth import tokens
from app.config import Settings
from app.logging import redact
from app.main import create_app

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CLERK: dict[str, Any] = dict(
    auth_mode="clerk",
    clerk_issuer="https://clerk.test",
    clerk_jwks_url="https://clerk.test/jwks",
    clerk_authorized_parties="http://localhost:3000",
)


def clerk_token(**overrides: Any) -> dict[str, str]:
    claims = {
        "sub": "user_1",
        "iss": "https://clerk.test",
        "azp": "http://localhost:3000",
        "exp": int(time.time()) + 60,
        "email": "founder@new.example",
        "email_verified": True,
        **overrides,
    }
    return {"Authorization": f"Bearer {jwt.encode(claims, KEY, algorithm='RS256')}"}


@pytest.fixture
async def clerk(monkeypatch: pytest.MonkeyPatch, data: None):  # type: ignore[no-untyped-def]
    # Only the JWKS download is replaced; signature and claim checks run for real.
    monkeypatch.setattr(tokens, "get_clerk_signing_key", lambda *_: KEY.public_key())
    app = create_app(Settings(**CLERK))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        yield client


async def test_clerk_links_invited_user_by_verified_email(clerk: AsyncClient) -> None:
    res = await clerk.get("/api/v1/me", headers=clerk_token())
    assert res.status_code == 200, res.text
    assert res.json()["name"] == "Nia Founder"
    other = await clerk.get("/api/v1/me", headers=clerk_token(sub="user_2"))
    assert other.status_code == 403


@pytest.mark.parametrize(
    "bad",
    [
        {"azp": "https://evil.example"},
        {"iss": "https://evil.example"},
        {"exp": 1},
    ],
)
async def test_clerk_rejects_bad_claims(clerk: AsyncClient, bad: dict[str, Any]) -> None:
    assert (await clerk.get("/api/v1/me", headers=clerk_token(**bad))).status_code == 401


async def test_clerk_unverified_email_cannot_claim_account(clerk: AsyncClient) -> None:
    res = await clerk.get("/api/v1/me", headers=clerk_token(email_verified=False))
    assert res.status_code == 403


async def test_clerk_org_maps_to_tenant(clerk: AsyncClient) -> None:
    org = {"o": {"id": "org_1", "rol": "admin"}}
    res = await clerk.post(
        "/api/v1/tenants", headers=clerk_token(**org), json={"name": "N", "slug": "n-co"}
    )
    assert res.status_code == 201, res.text
    assert (await clerk.get("/api/v1/tenant", headers=clerk_token(**org))).status_code == 200
    unknown = clerk_token(o={"id": "org_2", "rol": "admin"})
    assert (await clerk.get("/api/v1/tenant", headers=unknown)).status_code == 403


async def test_dev_login_absent_in_clerk_mode(clerk: AsyncClient) -> None:
    res = await clerk.post("/api/v1/auth/dev/login", json={"email": "admin@acme.example"})
    assert res.status_code == 404


def test_production_refuses_unsafe_config() -> None:
    # The test process sets CRAWL_TEST_HOSTS (also refused in production): clear it so each
    # check below fails for the reason it names.
    clean = {"crawl_test_hosts": ""}
    with pytest.raises(ValidationError, match="AUTH_MODE=dev is refused"):
        Settings(env="production", auth_mode="dev", **clean)
    with pytest.raises(ValidationError, match="Placeholder"):
        Settings(env="production", customer_token_secret="change-me" * 5, **CLERK, **clean)
    with pytest.raises(ValidationError, match="32"):
        Settings(customer_token_secret="short")


def test_log_redaction() -> None:
    out = redact(
        {
            "authorization": "x",
            "nested": {"api_key": "y"},
            "msg": "Bearer abc.def for jane@x.com at postgresql+asyncpg://u:hunter2@db/x",
        }
    )
    assert out["authorization"] == "[REDACTED]"
    assert out["nested"]["api_key"] == "[REDACTED]"
    for leaked in ["abc.def", "jane@x.com", "hunter2"]:
        assert leaked not in out["msg"]
