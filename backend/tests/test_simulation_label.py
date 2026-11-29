"""Phase 8.0: a customer must be able to tell simulated (mock model) answers from real ones.

The widget's flag comes from the running provider; each AI reply's tag comes from the recorded
run that produced it, so a reply keeps its true origin after the provider changes."""

from typing import Any

from httpx import AsyncClient

from tests.agent_helpers import Scripted, agents, new_conversation
from tests.helpers import customer
from tests.phase4_helpers import CANCEL, confirm, propose, say, verified_chat


class RealLike(Scripted):
    """Behaves like the scripted mock but reports itself as a real provider (no network)."""

    name = "groq"
    simulated = False
    model = "real-model-under-test"


async def config(c: AsyncClient) -> Any:
    res = await c.get("/api/v1/public/widget/wk_demo_acme/config")
    assert res.status_code == 200, res.text
    return res.json()


async def history(c: AsyncClient, headers: dict[str, str], cid: str) -> list[Any]:
    res = await c.get(f"/api/v1/public/conversations/{cid}/messages", headers=headers)
    assert res.status_code == 200, res.text
    rows: list[Any] = res.json()
    return rows


async def test_widget_config_reports_the_running_provider() -> None:
    async with agents() as c:
        assert (await config(c))["simulated"] is True
    async with agents(RealLike()) as c:
        assert (await config(c))["simulated"] is False


async def test_each_reply_keeps_the_origin_of_the_run_that_wrote_it() -> None:
    async with agents() as c:  # mock
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        first = await say(c, headers, cid, "What is your return window?")
    assert first["reply"]["simulated_turn"] is True
    async with agents(RealLike()) as c:  # the deployment switched to a real provider
        second = await say(c, headers, cid, "And how long do refunds take?")
        rows = await history(c, headers, cid)
    assert second["reply"]["simulated_turn"] is False
    ai = [r for r in rows if r["role"] == "ai"]
    assert [r["simulated_turn"] for r in ai] == [True, False]  # the old reply stays "simulated"
    assert all(r["simulated_turn"] is None for r in rows if r["role"] == "customer")


async def test_code_written_action_results_are_not_tagged_as_model_output() -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        assert (await confirm(c, headers, action)).status_code == 200
        rows = await history(c, headers, cid)
    results = [r for r in rows if r["role"] == "ai" and "Verified" in r["content"]]
    assert results and all(r["simulated_turn"] is None for r in results)
