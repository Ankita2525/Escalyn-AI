"""Live updates over real HTTP against real PostgreSQL: delivery, commit ordering, replay,
duplicates and who may subscribe to what."""

from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.agent_helpers import chat, new_conversation
from tests.conftest import APP_URL
from tests.helpers import customer
from tests.phase4_helpers import CANCEL, confirm, propose, sql, staff, verified_chat
from tests.phase5_helpers import (
    customer_url,
    is_type,
    listen,
    live,
    reply,
    takeover,
    thread,
    turn_events,
)

FAST = {"sse_poll_seconds": 0.05}


async def test_customer_receives_messages_ownership_and_operator_replies() -> None:
    async with live(**FAST) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        operator = await staff(c, "operator")
        async with listen(c, customer_url(cid), headers) as stream:
            assert (await stream.next()).event == "ready"
            await chat(c, headers, cid, "hello")
            got = await turn_events(stream)
            types = [f.data["type"] for f in got]
            assert types.count("message.created") == 2 and "turn.started" in types
            assert (await takeover(c, operator, cid)).status_code == 200
            await stream.until(is_type("conversation.updated"))
            sent = await reply(c, operator, cid, "A person here. How can I help?")
            assert sent.status_code == 201, sent.text
            event = (await stream.until(is_type("message.created")))[-1]
            assert event.data["ref"] == sent.json()["id"]
            seqs = [f.data["seq"] for f in stream.seen if f.event == "change"]
    # Gap-free and strictly increasing per customer conversation.
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs))) and seqs[0] == 1
    # Events carry identifiers only: no message text, names or amounts on the wire.
    assert all(
        set(f.data) <= {"seq", "type", "conversation_id", "ref", "cursor"} for f in stream.seen
    )


async def test_replay_after_disconnect_has_no_gaps_and_no_duplicates() -> None:
    async with live(**FAST) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        async with listen(c, customer_url(cid), headers) as stream:
            await stream.next()
            await chat(c, headers, cid, "hello")
            first = await turn_events(stream)
        cursor = first[-1].id
        assert cursor
        await chat(c, headers, cid, "hello again")  # while disconnected
        async with listen(c, customer_url(cid, cursor), headers) as stream:
            assert (await stream.next()).data["cursor"] == cursor
            missed = await turn_events(stream)
        seqs = [f.data["seq"] for f in missed]
        assert seqs == list(range(cursor + 1, cursor + 1 + len(seqs)))
        # Replaying from zero gives the same history again, with the same ids.
        async with listen(c, customer_url(cid, 0), headers) as stream:
            await stream.next()
            replayed = await stream.until(lambda f: f.id == seqs[-1])
        assert [f.id for f in replayed] == list(range(1, seqs[-1] + 1))
        # A cursor from the future (restored backup) tells the client to start over.
        async with listen(c, customer_url(cid, 10_000), headers) as stream:
            frame = await stream.next()
            assert frame.event == "reset" and frame.data["cursor"] == seqs[-1]


async def test_events_appear_only_after_commit_and_late_commits_are_not_skipped(
    owner: AsyncEngine,
) -> None:
    async with live(**FAST) as c:
        headers, other = await customer(c), await customer(c)
        slow = await new_conversation(c, headers)
        fast = await new_conversation(c, other)
        admin = await staff(c)
        insert = text(
            "INSERT INTO messages (id, tenant_id, conversation_id, role, content, citations, "
            "turn_id) SELECT :id, tenant_id, id, 'system', :content, '[]', NULL "
            "FROM conversations WHERE id = :conversation"
        )
        async with listen(c, "/api/v1/events", admin) as everyone:
            await everyone.next()
            async with listen(c, customer_url(slow), headers) as mine:
                await mine.next()
                connection = await owner.connect()
                open_transaction = await connection.begin()
                await connection.execute(
                    insert, {"id": str(uuid4()), "content": "slow", "conversation": slow}
                )
                # Another transaction commits while the first is still open.
                await chat(c, other, fast, "hello")
                await everyone.until(lambda f: f.data.get("conversation_id") == fast)
                assert await mine.quiet(0.4) == []  # nothing uncommitted is visible
                await open_transaction.commit()
                await connection.close()
            # The earlier-started, later-committed event gets a HIGHER sequence number,
            # so a subscriber that already moved on still receives it.
            late = await everyone.until(lambda f: f.data.get("conversation_id") == slow)
            ids = [f.id for f in everyone.seen if f.event == "change"]
    assert ids == sorted(ids) and len(ids) == len(set(ids)) and late
    rolled_back = await owner.connect()
    transaction = await rolled_back.begin()
    before = await sql(owner, "SELECT count(*) FROM conversation_events")
    await rolled_back.execute(
        insert, {"id": str(uuid4()), "content": "never", "conversation": slow}
    )
    await transaction.rollback()
    await rolled_back.close()
    assert await sql(owner, "SELECT count(*) FROM conversation_events") == before


async def test_subscriptions_are_isolated_by_customer_tenant_and_audience() -> None:
    async with live(**FAST) as c:
        alice, mallory = await customer(c), await customer(c)
        globex_customer = await customer(c, "wk_demo_globex")
        cid = await new_conversation(c, alice)
        for intruder in [mallory, globex_customer]:
            assert (await c.get(customer_url(cid), headers=intruder)).status_code == 404
        assert (await c.get(customer_url(cid))).status_code == 401
        admin = await staff(c)
        assert (await c.get(customer_url(cid), headers=admin)).status_code == 401
        assert (await c.get("/api/v1/events", headers=alice)).status_code == 401
        assert (await c.get("/api/v1/events")).status_code == 401
        # A token in the URL is not accepted.
        token = alice["Authorization"].split()[1]
        assert (await c.get(f"{customer_url(cid)}?token={token}")).status_code == 401
        forged = {**admin, "X-Tenant-Id": (await staff(c, "admin", "globex"))["X-Tenant-Id"]}
        assert (await c.get("/api/v1/events", headers=forged)).status_code in (403, 404)

        globex = await staff(c, "admin", "globex")
        async with listen(c, "/api/v1/events", globex) as foreign:
            await foreign.next()
            async with listen(c, customer_url(cid), alice) as mine:
                await mine.next()
                operator = await staff(c, "operator")
                await chat(c, alice, cid, "hello")
                await takeover(c, operator, cid)
                note = await c.post(
                    f"/api/v1/inbox/{cid}/notes", headers=operator, json={"content": "secret"}
                )
                assert note.status_code == 201, note.text
                visible = {f.data["type"] for f in await mine.quiet(0.6)}
            assert await foreign.quiet(0.3) == []
    assert visible == {
        "message.created", "turn.started", "turn.finished", "conversation.updated",
    }  # fmt: skip
    # Row-level security agrees even if a route forgot its filter.
    engine = create_async_engine(APP_URL)
    async with engine.begin() as conn:
        tenant = admin["X-Tenant-Id"]
        await conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant})
        await conn.execute(text("SELECT set_config('app.audience', 'public', true)"))
        audiences = (
            await conn.execute(text("SELECT DISTINCT audience FROM conversation_events"))
        ).scalars()
        assert set(audiences) == {"customer"}
        for table in [
            "conversation_notes", "notifications", "copilot_drafts", "conversation_reads",
            "notification_reads",
        ]:  # fmt: skip
            assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar() == 0
    await engine.dispose()


async def test_revoked_or_expired_sessions_lose_the_stream_and_cannot_reconnect(
    owner: AsyncEngine,
) -> None:
    async with live(**FAST) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        async with listen(c, customer_url(cid), headers) as stream:
            await stream.next()
            assert (await c.post("/api/v1/public/sessions/end", headers=headers)).status_code == 204
            ended = (await stream.until(lambda f: f.event == "end"))[-1]
            assert ended.data == {"reason": "unauthorized"}
        # A stolen copy of the token is worthless after "End chat".
        assert (await c.get(customer_url(cid), headers=headers)).status_code == 401
        assert (await chat(c, headers, cid, "replay")).status_code == 401

        headers = await customer(c)
        cid = await new_conversation(c, headers)
        async with listen(c, customer_url(cid), headers) as stream:
            await stream.next()
            await sql(owner, "UPDATE customer_sessions SET expires_at = now() - interval '1 s'")
            assert (await stream.until(lambda f: f.event == "end"))[-1].data == {
                "reason": "unauthorized"
            }


async def test_removed_staff_lose_the_stream(owner: AsyncEngine) -> None:
    async with live(**FAST) as c:
        operator = await staff(c, "operator")
        async with listen(c, "/api/v1/events", operator) as stream:
            await stream.next()
            await sql(owner, "DELETE FROM memberships WHERE role = 'operator'")
            assert (await stream.until(lambda f: f.event == "end"))[-1].data == {
                "reason": "unauthorized"
            }


async def test_stream_limit_rotation_and_heartbeat() -> None:
    settings = {**FAST, "sse_max_streams_per_principal": 1, "sse_max_seconds": 1}
    async with live(**settings, sse_heartbeat_seconds=0.1) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        async with listen(c, customer_url(cid), headers) as stream:
            await stream.next()
            over = await c.get(customer_url(cid), headers=headers)
            assert over.status_code == 429 and over.headers["retry-after"]
            assert (await stream.until(lambda f: f.event == "end"))[-1].data == {"reason": "rotate"}
        async with listen(c, customer_url(cid), headers) as stream:  # the slot was freed
            async for line in stream.lines:
                if line.startswith(": keep-alive"):
                    break


async def test_action_status_and_approval_events_reach_both_sides() -> None:
    async with live(**FAST) as c:
        headers, cid = await verified_chat(c)
        admin = await staff(c)
        async with listen(c, "/api/v1/events", admin) as everyone:
            await everyone.next()
            async with listen(c, customer_url(cid), headers) as mine:
                await mine.next()
                action = await propose(c, headers, cid, CANCEL)
                await mine.until(is_type("action.updated"))
                assert (await confirm(c, headers, action)).status_code == 200
                await mine.until(
                    lambda f: (
                        is_type("message.created")(f)
                        and any(x.data.get("type") == "action.updated" for x in mine.seen)
                    )
                )
            await everyone.until(is_type("action.updated"))
        final = await thread(c, headers, cid)
    assert "cancel" in final[-1]["content"].lower()


async def test_duplicate_client_messages_are_stored_and_answered_once(owner: AsyncEngine) -> None:
    async with live(**FAST) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        url = f"/api/v1/public/conversations/{cid}/messages"
        body = {"content": "hello", "client_id": str(uuid4())}
        first = await c.post(url, headers=headers, json=body)
        again = await c.post(url, headers=headers, json=body)
        assert first.json()["ai_status"] == "replied"
        assert again.json()["ai_status"] == "duplicate" and again.json()["id"] == first.json()["id"]
        changed = await c.post(url, headers=headers, json={**body, "content": "other"})
        assert changed.status_code == 409
        assert [m["role"] for m in await thread(c, headers, cid)] == ["customer", "ai"]
    assert await sql(owner, "SELECT count(*) FROM agent_runs") == [(1,)]
