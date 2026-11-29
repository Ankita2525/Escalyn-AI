"""Drive the Phase 4 flows exactly as the browser does: public and staff HTTP APIs."""

import re
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.agent_helpers import chat, new_conversation
from tests.helpers import customer, login

CANCEL = "Please cancel my order #A-1002"
REFUND_SMALL = "The ceramic mug on order #A-1001 arrived damaged, please refund it"
REFUND_LARGE = "The standing desk on order #A-1005 arrived damaged, please refund it"


async def sql(owner: AsyncEngine, query: str, **params: Any) -> list[Any]:
    async with owner.begin() as conn:
        result = await conn.execute(text(query), params)
        return list(result.all()) if result.returns_rows else []


async def staff(c: AsyncClient, who: str = "admin", org: str = "acme") -> dict[str, str]:
    return await login(c, f"{who}@{org}.example", org)


async def emailed_code(c: AsyncClient, email: str, org: str = "acme") -> str:
    """Read the SANDBOX inbox, standing in for the customer's email."""
    res = await c.get("/api/v1/sandbox/outbox", headers=await staff(c, "admin", org))
    assert res.status_code == 200, res.text
    body = next(m["body"] for m in res.json() if m["recipient"] == email)
    match = re.search(r"\b(\d{6})\b", body)
    assert match
    return match.group(1)


async def verify(
    c: AsyncClient, headers: dict[str, str], email: str = "alice@example.com", org: str = "acme"
) -> None:
    res = await c.post("/api/v1/public/verify/start", headers=headers, json={"email": email})
    assert res.status_code == 202, res.text
    code = await emailed_code(c, email, org)
    res = await c.post("/api/v1/public/verify/complete", headers=headers, json={"code": code})
    assert res.status_code == 200, res.text


async def verified_chat(
    c: AsyncClient, email: str = "alice@example.com", org: str = "acme"
) -> tuple[dict[str, str], str]:
    headers = await customer(c, f"wk_demo_{org}")
    conversation = await new_conversation(c, headers)
    await verify(c, headers, email, org)
    return headers, conversation


async def say(c: AsyncClient, headers: dict[str, str], conversation: str, message: str) -> Any:
    res = await chat(c, headers, conversation, message)
    assert res.status_code == 201, res.text
    return res.json()


async def actions(c: AsyncClient, headers: dict[str, str], conversation: str) -> list[Any]:
    res = await c.get(f"/api/v1/public/conversations/{conversation}/actions", headers=headers)
    assert res.status_code == 200, res.text
    rows: list[Any] = res.json()
    return rows


async def propose(c: AsyncClient, headers: dict[str, str], conversation: str, message: str) -> Any:
    body = await say(c, headers, conversation, message)
    rows = await actions(c, headers, conversation)
    assert rows, body["reply"]
    return rows[0]


async def confirm(c: AsyncClient, headers: dict[str, str], action: Any, **override: Any) -> Any:
    return await c.post(
        f"/api/v1/public/actions/{action['id']}/confirm",
        headers=headers,
        json={"params_hash": override.get("params_hash", action["params_hash"])},
    )


async def decide(
    c: AsyncClient, who: dict[str, str], action: Any, verb: str = "approve", **override: Any
) -> Any:
    return await c.post(
        f"/api/v1/actions/{action['id']}/{verb}",
        headers=who,
        json={"params_hash": override.get("params_hash", action["params_hash"])},
    )


async def detail(c: AsyncClient, action_id: str) -> Any:
    res = await c.get(f"/api/v1/actions/{action_id}", headers=await staff(c))
    assert res.status_code == 200, res.text
    return res.json()


async def messages(c: AsyncClient, headers: dict[str, str], conversation: str) -> list[str]:
    res = await c.get(f"/api/v1/public/conversations/{conversation}/messages", headers=headers)
    return [m["content"] for m in res.json() if m["role"] == "ai"]


async def effects(owner: AsyncEngine, operation: str) -> int:
    """How many times the commerce system actually APPLIED an operation."""
    table = {"cancel": "sb_idempotency", "refund": "sb_refunds", "ticket": "sb_tickets"}[operation]
    if operation == "cancel":
        rows = await sql(
            owner,
            "SELECT count(*) FROM sandbox.sb_idempotency "
            "WHERE operation = 'cancel' AND status_code < 300",
        )
    else:
        where = " WHERE ref NOT LIKE '%SEED%'" if table == "sb_refunds" else ""
        rows = await sql(owner, f"SELECT count(*) FROM sandbox.{table}{where}")  # noqa: S608
    return int(rows[0][0])


async def fault(c: AsyncClient, operation: str, mode: str, **extra: Any) -> None:
    res = await c.put(
        "/api/v1/sandbox/faults",
        headers=await staff(c),
        json={"operation": operation, "mode": mode, **extra},
    )
    assert res.status_code == 200, res.text
