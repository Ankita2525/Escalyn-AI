from httpx import AsyncClient


async def login(c: AsyncClient, email: str, tenant_slug: str | None = None) -> dict[str, str]:
    res = await c.post("/api/v1/auth/dev/login", json={"email": email})
    assert res.status_code == 200, res.text
    headers = {"Authorization": f"Bearer {res.json()['token']}"}
    if tenant_slug:
        me = (await c.get("/api/v1/me", headers=headers)).json()
        headers["X-Tenant-Id"] = next(
            m["tenant_id"] for m in me["memberships"] if m["tenant_slug"] == tenant_slug
        )
    return headers


async def customer(c: AsyncClient, key: str = "wk_demo_acme") -> dict[str, str]:
    res = await c.post("/api/v1/public/sessions", json={"widget_public_key": key})
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


async def conversation(c: AsyncClient, headers: dict[str, str], message: str = "hello") -> str:
    res = await c.post("/api/v1/public/conversations", headers=headers)
    assert res.status_code == 201, res.text
    cid: str = res.json()["id"]
    res = await c.post(
        f"/api/v1/public/conversations/{cid}/messages", headers=headers, json={"content": message}
    )
    assert res.status_code == 201, res.text
    return cid
