"""Every analytics number is checked against records this test creates."""

# ruff: noqa: F811  (pytest fixtures imported from another test module)
from datetime import UTC, datetime
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.evals.harness import publish_summary
from tests.agent_helpers import agents, new_conversation
from tests.conftest import OWNER_URL  # noqa: F401
from tests.helpers import customer
from tests.phase4_helpers import (
    CANCEL,
    REFUND_LARGE,
    confirm,
    decide,
    propose,
    say,
    sql,
    staff,
    verified_chat,
)
from tests.phase5_helpers import takeover


async def fetch(c: AsyncClient, headers: dict[str, str], window: str = "7d") -> Any:
    res = await c.get(f"/api/v1/analytics?window={window}", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


async def test_empty_tenant_has_zero_counts_and_null_rates(client: AsyncClient) -> None:
    data = await fetch(client, await staff(client, "admin"))
    assert data["conversations"]["with_customer_message"] == 0
    for r in (
        data["conversations"]["handoff"], data["conversations"]["resolved"],
        data["actions"]["completion"], data["recovery"]["recovered"],
    ):  # fmt: skip
        assert r == {"numerator": 0, "denominator": 0, "rate": None}
    assert data["turns"]["models"] == []


async def test_numbers_match_the_records(owner: AsyncEngine) -> None:
    async with agents() as c:
        admin = await staff(c, "admin")
        manager = await staff(c, "manager")
        # 1: cancel, confirmed and executed
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        assert (await confirm(c, headers, action)).status_code == 200
        # 2: large refund, confirmed, approved by a manager
        headers2, cid2 = await verified_chat(c)
        refund = await propose(c, headers2, cid2, REFUND_LARGE)
        assert (await confirm(c, headers2, refund)).status_code == 200
        assert (await decide(c, manager, refund)).status_code == 200
        # 3: a handoff, later resolved by a person
        third = await customer(c)
        cid3 = await new_conversation(c, third)
        await say(c, third, cid3, "I want to talk to a human")
        operator = await staff(c, "operator")
        assert (await takeover(c, operator, cid3)).status_code == 200
        assert (
            await c.post(f"/api/v1/conversations/{cid3}/resolve", headers=operator)
        ).status_code == 200
        await new_conversation(c, third)  # 4: opened and never used
        data = await fetch(c, admin)

    conv = data["conversations"]
    assert (conv["started"], conv["with_customer_message"], conv["empty"]) == (4, 3, 1)
    assert (conv["handoff"]["numerator"], conv["handoff"]["denominator"]) == (1, 3)
    assert conv["resolved"]["numerator"] == 1
    assert conv["resolved_without_a_person"]["numerator"] == 0
    assert (conv["owned_by_ai"], conv["owned_by_human"]) == (2, 0)
    assert sum(n for _, n in conv["per_day"]) == 3
    assert data["actions"]["created"] == 2
    assert data["actions"]["completion"] == {"numerator": 2, "denominator": 2, "rate": 1.0}
    assert data["approvals"] == {
        "requested": 1, "approved": 1, "rejected_by_staff": 0,
        "closed_without_decision": 0, "waiting": 0,
    }  # fmt: skip
    turns = data["turns"]
    stored = await sql(owner, "select count(*) n, sum(llm_calls) calls from agent_runs")
    assert turns["turns"] == stored[0].n
    (group,) = turns["models"]
    assert group["simulated"] and group["model_calls"] == stored[0].calls
    assert group["tokens_in"] is None and group["turns_with_token_usage"] == 0
    assert turns["agents"]["transaction"] == 2 and turns["intents"]


async def test_window_excludes_older_records(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        await say(c, headers, cid, "hello")
        await sql(owner, "update conversations set created_at = now() - interval '10 days'")
        await sql(owner, "update agent_runs set created_at = now() - interval '10 days'")
        admin = await staff(c, "admin")
        week, month = await fetch(c, admin, "7d"), await fetch(c, admin, "30d")
        assert (await c.get("/api/v1/analytics?window=1y", headers=admin)).status_code == 422
    assert week["conversations"]["with_customer_message"] == 0 and week["turns"]["turns"] == 0
    assert month["conversations"]["with_customer_message"] == 1 and month["turns"]["turns"] == 1


async def test_analytics_is_tenant_scoped_and_role_authorized(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        await say(c, headers, cid, "hello")
        report = {
            "kind": "deterministic_simulation", "started_at": datetime.now(UTC).isoformat(),
            "config": {"provider": "mock", "model": "mock"}, "summary": {},
            "stopped_early": False,
        }  # fmt: skip
        await publish_summary(owner, "acme", report)
        for path in ("/api/v1/analytics", "/api/v1/analytics/evaluations"):
            assert (await c.get(path)).status_code == 401
            assert (await c.get(path, headers=headers)).status_code == 401  # customer token
            assert (await c.get(path, headers=await staff(c, "operator"))).status_code == 403
        assert (await c.get("/api/v1/analytics", headers=await staff(c, "manager"))).is_success
        globex = await staff(c, "admin", "globex")
        assert (await fetch(c, globex))["conversations"]["started"] == 0
        assert (await c.get("/api/v1/analytics/evaluations", headers=globex)).json() == []
        acme = await staff(c, "admin")
        forged = {**globex, "X-Tenant-Id": acme["X-Tenant-Id"]}
        assert (await c.get("/api/v1/analytics", headers=forged)).status_code == 403
        listed = (await c.get("/api/v1/analytics/evaluations", headers=acme)).json()
        assert [e["simulated"] for e in listed] == [True]
        # Evaluation results never count as operational activity.
        assert (await fetch(c, acme))["turns"]["turns"] == 1
