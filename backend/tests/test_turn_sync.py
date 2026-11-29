"""Phase 6: what a customer can do while their own turn is still being answered.

Reported on a real machine (Phase 5): HTTP 409 "still replying" right after a refund
approval. Cause: the refund could be confirmed and approved before its turn had finished."""

# ruff: noqa: F811  (pytest fixtures imported from another test module)
import asyncio
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncEngine

from tests.agent_helpers import Scripted, agents, chat
from tests.phase4_helpers import REFUND_LARGE, actions, confirm, sql, verified_chat
from tests.test_knowledge import worker, worker_engine  # noqa: F401 - fixtures
from tests.test_support import OPEN_GATE, kb  # noqa: F401 - fixtures


class HeldProvider(Scripted):
    """Holds the turn open after the transaction agent proposed, before anything is sent."""

    def __init__(self) -> None:
        super().__init__()
        self.release = asyncio.Event()
        self.hold = True

    async def complete(self, request: Any) -> Any:
        if request.role in ("knowledge", "verifier") and self.hold:
            await self.release.wait()
        return await super().complete(request)


async def test_proposal_is_not_offered_before_its_turn_is_delivered(
    kb: dict[str, str], owner: AsyncEngine
) -> None:
    llm = HeldProvider()
    async with agents(llm, **OPEN_GATE) as c:
        headers, cid = await verified_chat(c)
        turn = asyncio.create_task(chat(c, headers, cid, REFUND_LARGE))
        rows: list[Any] = []
        for _ in range(100):
            rows = await sql(owner, "select id, params_hash from actions")
            if rows:
                break
            await asyncio.sleep(0.05)
        assert rows, "the proposal exists while the turn is still running"
        early = {"id": str(rows[0].id), "params_hash": rows[0].params_hash}

        assert await actions(c, headers, cid) == []  # not shown yet
        res = await confirm(c, headers, early)  # and not confirmable with a guessed id
        assert res.status_code == 409 and "still preparing" in res.json()["detail"]

        # The lease guard is unchanged, and its conflict is machine readable.
        message = {"content": "hello?", "client_id": str(uuid4())}
        url = f"/api/v1/public/conversations/{cid}/messages"
        busy = await c.post(url, headers=headers, json=message)
        assert busy.status_code == 409 and busy.json()["code"] == "turn_in_progress"

        llm.hold = False
        llm.release.set()
        assert (await turn).status_code == 201
        offered = await actions(c, headers, cid)
        assert [a["state"] for a in offered] == ["awaiting_confirmation"]
        assert (await confirm(c, headers, offered[0])).status_code == 200

        # The refused message stored nothing; the same client_id now goes through once.
        again = await c.post(url, headers=headers, json=message)
        assert again.status_code == 201 and again.json()["ai_status"] != "duplicate"
        assert (await c.post(url, headers=headers, json=message)).json()["ai_status"] == (
            "duplicate"
        )
        thread = (await c.get(url, headers=headers)).json()
        assert [m["content"] for m in thread].count("hello?") == 1

        # Other conflicts carry no retry code.
        other = await c.post(url, headers=headers, json={**message, "content": "changed"})
        assert other.status_code == 409 and "code" not in other.json()
