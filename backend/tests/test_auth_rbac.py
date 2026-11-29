import time

import jwt
from httpx import AsyncClient

from tests.helpers import customer, login


async def test_requires_valid_token(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/me")).status_code == 401
    bad = {"Authorization": "Bearer nonsense"}
    res = await client.get("/api/v1/me", headers=bad)
    assert res.status_code == 401
    assert res.headers["content-type"] == "application/problem+json"


async def test_forged_and_expired_staff_tokens_rejected(client: AsyncClient) -> None:
    good = await login(client, "admin@acme.example")
    claims = jwt.decode(good["Authorization"].split()[1], options={"verify_signature": False})
    secret = "test-dev-secret-0123456789-0123456789"
    for token in [
        jwt.encode(claims, "x" * 40, algorithm="HS256"),
        jwt.encode({**claims, "exp": int(time.time()) - 5}, secret, algorithm="HS256"),
        jwt.encode(claims, None, algorithm="none"),
    ]:
        res = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 401


async def test_customer_and_staff_tokens_are_not_interchangeable(client: AsyncClient) -> None:
    staff = await login(client, "admin@acme.example")
    anon = await customer(client)
    assert (await client.get("/api/v1/me", headers=anon)).status_code == 401
    assert (await client.get("/api/v1/public/conversations", headers=staff)).status_code == 401


async def test_dev_login_never_creates_users(client: AsyncClient) -> None:
    res = await client.post("/api/v1/auth/dev/login", json={"email": "stranger@x.example"})
    assert res.status_code == 401


async def test_role_matrix(client: AsyncClient) -> None:
    expected = {  # email: (read tenant, list members, rename, add member)
        "admin@acme.example": (200, 200, 200, 201),
        "manager@acme.example": (200, 200, 403, 403),
        "operator@acme.example": (200, 403, 403, 403),
    }
    for email, codes in expected.items():
        h = await login(client, email, "acme")
        actual = (
            (await client.get("/api/v1/tenant", headers=h)).status_code,
            (await client.get("/api/v1/members", headers=h)).status_code,
            (await client.patch("/api/v1/tenant", headers=h, json={"name": "A"})).status_code,
            (
                await client.post(
                    "/api/v1/members",
                    headers=h,
                    json={"email": "new@acme.example", "name": "New", "role": "operator"},
                )
            ).status_code,
        )
        assert actual == codes, email


async def test_onboarding_creates_tenant_with_admin(client: AsyncClient) -> None:
    h = await login(client, "founder@new.example")
    assert (await client.get("/api/v1/me", headers=h)).json()["memberships"] == []
    res = await client.post("/api/v1/tenants", headers=h, json={"name": "New", "slug": "new-co"})
    assert res.status_code == 201, res.text
    assert res.json()["widget_public_key"].startswith("wk_")
    me = (await client.get("/api/v1/me", headers=h)).json()
    assert [m["role"] for m in me["memberships"]] == ["admin"]
    dup = await client.post("/api/v1/tenants", headers=h, json={"name": "X", "slug": "acme"})
    assert dup.status_code == 409


async def test_last_admin_cannot_be_removed_or_demoted(client: AsyncClient) -> None:
    h = await login(client, "admin@acme.example", "acme")
    members = (await client.get("/api/v1/members", headers=h)).json()
    admin = next(m for m in members if m["role"] == "admin")
    url = f"/api/v1/members/{admin['id']}"
    assert (await client.delete(url, headers=h)).status_code == 409
    assert (await client.patch(url, headers=h, json={"role": "operator"})).status_code == 409


async def test_removed_member_loses_access_immediately(client: AsyncClient) -> None:
    admin = await login(client, "admin@acme.example", "acme")
    operator = await login(client, "operator@acme.example", "acme")
    members = (await client.get("/api/v1/members", headers=admin)).json()
    target = next(m for m in members if m["role"] == "operator")
    res = await client.delete(f"/api/v1/members/{target['id']}", headers=admin)
    assert res.status_code == 204
    assert (await client.get("/api/v1/tenant", headers=operator)).status_code == 403


async def test_client_supplied_tenant_fields_rejected(client: AsyncClient) -> None:
    res = await client.post(
        "/api/v1/public/sessions", json={"widget_public_key": "wk_demo_acme", "tenant_id": "x"}
    )
    assert res.status_code == 422
