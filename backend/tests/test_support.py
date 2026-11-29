"""Inbox, takeover races, operator replies, copilot privacy, notifications, approvals,
widget configuration and limits. Real PostgreSQL and the real sandbox service."""

# ruff: noqa: F811  (pytest fixtures imported from another test module)
import json
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.delete_tenant import delete_tenant
from app.modules.agents.llm.base import ProviderUnavailable
from tests.agent_helpers import Scripted, agents, chat, new_conversation
from tests.conftest import OWNER_URL
from tests.helpers import customer, login
from tests.phase4_helpers import (
    CANCEL,
    REFUND_LARGE,
    REFUND_SMALL,
    actions,
    confirm,
    decide,
    effects,
    fault,
    propose,
    say,
    sql,
    staff,
    verified_chat,
)
from tests.phase5_helpers import inbox_detail, reply, takeover, thread
from tests.test_agents import OPEN_GATE, QUESTION, WINDOW, kb, window_answer  # noqa: F401
from tests.test_knowledge import worker, worker_engine  # noqa: F401 - fixtures

PLAYBOOK = "Any refund above 100 dollars needs approval from a support manager."


async def me(c: AsyncClient, who: dict[str, str]) -> str:
    user_id: str = (await c.get("/api/v1/me", headers=who)).json()["id"]
    return user_id


async def listing(c: AsyncClient, who: dict[str, str], **params: str) -> list[Any]:
    res = await c.get("/api/v1/inbox", headers=who, params=params)
    assert res.status_code == 200, res.text
    rows: list[Any] = res.json()
    return rows


# ---- inbox ---------------------------------------------------------------------------------
async def test_inbox_list_filters_search_unread_and_tenant_scope(client: AsyncClient) -> None:
    c = client
    headers, other = await customer(c), await customer(c)
    first = await new_conversation(c, headers)
    second = await new_conversation(c, other)
    await new_conversation(c, other)  # empty: never listed
    await say(c, headers, first, "hello 100% unique_marker")
    await say(c, other, second, "hello")
    admin, operator = await staff(c), await staff(c, "operator")
    rows = await listing(c, admin)
    assert [r["id"] for r in rows] == [second, first]
    assert rows[1]["unread"] == 1 and rows[1]["last_message_role"] == "ai"
    assert [r["id"] for r in await listing(c, admin, q="100% unique_")] == [first]
    assert await listing(c, admin, q="100x unique") == []  # wildcards are literal
    assert await listing(c, admin, q="%") != [] and await listing(c, admin, q="zz%zz") == []
    assert (await c.get("/api/v1/inbox?view=nope", headers=admin)).status_code == 422

    # Unread is per person and never moves backwards.
    detail = await inbox_detail(c, admin, first)
    ids = [m["id"] for m in detail["messages"]]
    url = f"/api/v1/inbox/{first}/read"
    assert (await c.post(url, headers=admin, json={"message_id": ids[-1]})).status_code == 204
    assert (await c.post(url, headers=admin, json={"message_id": ids[0]})).status_code == 204
    assert (await inbox_detail(c, admin, first))["conversation"]["unread"] == 0
    assert (await inbox_detail(c, operator, first))["conversation"]["unread"] == 1

    await takeover(c, operator, first)
    priority = f"/api/v1/conversations/{first}/priority"
    assert (
        await c.patch(priority, headers=operator, json={"priority": "urgent"})
    ).status_code == 200
    for view, expected in [
        ("mine", [first]), ("human", [first]), ("escalated", [first]), ("ai", [second]),
        ("unassigned", []), ("resolved", []), ("approvals", []),
    ]:  # fmt: skip
        assert [r["id"] for r in await listing(c, operator, view=view)] == expected, view
    assert [r["id"] for r in await listing(c, operator, priority="urgent")] == [first]

    globex = await staff(c, "admin", "globex")
    assert await listing(c, globex, view="all") == []
    for method, path, body in [
        ("GET", f"/api/v1/inbox/{first}", None),
        ("GET", f"/api/v1/inbox/{first}/orders", None),
        ("POST", f"/api/v1/inbox/{first}/messages", {"content": "x", "client_id": str(uuid4())}),
        ("POST", f"/api/v1/inbox/{first}/notes", {"content": "x"}),
        ("POST", f"/api/v1/inbox/{first}/read", {"message_id": ids[0]}),
        ("POST", f"/api/v1/inbox/{first}/copilot", None),
        ("POST", f"/api/v1/conversations/{first}/assign", {"user_id": None}),
        ("PATCH", priority, {"priority": "low"}),
        ("POST", f"/api/v1/conversations/{first}/resolve", None),
        ("POST", f"/api/v1/conversations/{first}/reopen", None),
    ]:
        res = await c.request(method, path, headers=globex, json=body)
        assert res.status_code == 404, f"{method} {path} {res.status_code} {res.text}"
        # A customer token never opens a staff route.
        res = await c.request(method, path, headers=headers, json=body)
        assert res.status_code == 401, f"customer {method} {path} {res.status_code}"


async def test_assignment_roles_resolve_and_reopen(client: AsyncClient, owner: AsyncEngine) -> None:
    c = client
    headers = await customer(c)
    cid = await new_conversation(c, headers)
    await say(c, headers, cid, "hello")
    admin, manager = await staff(c), await staff(c, "manager")
    operator = await staff(c, "operator")
    ids = {name: await me(c, h) for name, h in
           [("admin", admin), ("manager", manager), ("operator", operator)]}  # fmt: skip
    url = f"/api/v1/conversations/{cid}"

    async def assign(who: dict[str, str], user: str | None) -> int:
        res = await c.post(f"{url}/assign", headers=who, json={"user_id": user})
        return res.status_code

    assert await assign(admin, None) == 409  # AI-owned: assign to a person
    assert await assign(operator, ids["manager"]) == 403
    assert await assign(manager, ids["admin"]) == 200
    assert await assign(operator, ids["operator"]) == 403  # cannot take someone else's
    assert (await reply(c, operator, cid, "not mine")).status_code == 409
    assert (await reply(c, manager, cid, "not mine either")).status_code == 409
    assert await assign(manager, str(uuid4())) == 404
    globex_user = await me(c, await staff(c, "admin", "globex"))
    assert await assign(manager, globex_user) == 404
    assert await assign(manager, ids["operator"]) == 200
    assert (await reply(c, operator, cid, "now it is mine")).status_code == 201
    assert await assign(operator, None) == 200  # give it back to the queue
    assert [r["id"] for r in await listing(c, admin, view="unassigned")] == [cid]
    assert (await c.post(f"{url}/resolve", headers=operator)).status_code == 403
    assert await assign(operator, ids["operator"]) == 200

    assert (await c.post(f"{url}/resolve", headers=operator)).status_code == 200
    assert (await c.post(f"{url}/resolve", headers=operator)).status_code == 409
    assert (await reply(c, operator, cid, "after")).status_code == 409
    assert (await c.post(f"{url}/release", headers=operator)).status_code == 409
    assert await assign(operator, ids["operator"]) == 409
    assert (await takeover(c, operator, cid)).status_code == 409
    assert (await chat(c, headers, cid, "are you there?")).status_code == 409
    assert (
        await c.post(f"/api/v1/public/conversations/{cid}/human", headers=headers)
    ).status_code == 409
    reopened = await c.post(f"{url}/reopen", headers=manager)
    assert reopened.json()["owner_type"] == "human"
    assert reopened.json()["owner_user_id"] == ids["manager"]  # never silently the AI
    roles = [m["role"] for m in await thread(c, headers, cid)]
    assert roles.count("system") == 2 and roles.count("operator") == 1
    audit = {r[0] for r in await sql(owner, "SELECT action FROM audit_log")}
    assert {"conversation.assigned", "conversation.resolved", "conversation.reopened",
            "conversation.replied"} <= audit  # fmt: skip


async def test_operator_reply_idempotency_and_what_customers_see(client: AsyncClient) -> None:
    c = client
    headers = await customer(c)
    cid = await new_conversation(c, headers)
    await say(c, headers, cid, "hello")
    operator = await staff(c, "operator")
    assert (await reply(c, operator, cid, "too early")).status_code == 409  # AI owns it
    await takeover(c, operator, cid)
    body = {"content": "Hi, this is a person.", "client_id": str(uuid4())}
    url = f"/api/v1/inbox/{cid}/messages"
    one = await c.post(url, headers=operator, json=body)
    two = await c.post(url, headers=operator, json=body)
    assert one.status_code == two.status_code == 201 and one.json()["id"] == two.json()["id"]
    clash = await c.post(url, headers=operator, json={**body, "content": "different"})
    assert clash.status_code == 409
    seen = await thread(c, headers, cid)
    assert [m["role"] for m in seen] == ["customer", "ai", "operator"]
    # No operator identity or staff flags reach the customer.
    # Phase 8C adds one boolean, `speakable` (may this be read aloud); still no staff data.
    assert set(seen[-1]) == {
        "id", "role", "content", "citations", "client_id", "created_at", "simulated_turn",
        "speakable",
    }  # fmt: skip
    assert isinstance(seen[-1]["speakable"], bool)
    assert seen[-1]["simulated_turn"] is None  # a person's reply is never tagged as model output
    state = await c.get(f"/api/v1/public/conversations/{cid}", headers=headers)
    assert set(state.json()) == {
        "id", "status", "owner_type", "assistant_working", "last_message_at",
    }  # fmt: skip
    # The customer's next message goes to the person, not the AI.
    assert (await say(c, headers, cid, "thanks"))["ai_status"] == "human_owned"


async def test_operator_account_data_is_withheld_from_later_model_prompts(
    owner: AsyncEngine,
) -> None:
    llm = Scripted()
    async with agents(llm) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        await say(c, headers, cid, "hello")
        operator = await staff(c, "operator")
        await takeover(c, operator, cid)
        secret = "Your order A-1001 for $24.00 is at zoe@example.com"
        sent = await reply(c, operator, cid, secret)
        assert sent.json()["sensitive"] is True
        await c.post(f"/api/v1/conversations/{cid}/release", headers=operator)
        llm.requests.clear()
        await say(c, headers, cid, "what can you help with?")
        assert llm.requests
        prompts = json.dumps([r.payload for r in llm.requests])
        assert "zoe@example.com" not in prompts


# ---- takeover and release ------------------------------------------------------------------
@pytest.mark.parametrize("how", ["operator_replies", "customer_button", "resolve"])
async def test_human_steps_in_during_inference(
    kb: dict[str, str],
    owner: AsyncEngine,
    how: str,
) -> None:
    async with agents(**OPEN_GATE) as setup:
        headers = await customer(setup)
        cid = await new_conversation(setup, headers)

    async def interrupt(_: Any) -> None:
        async with agents() as other:
            if how == "customer_button":
                res = await other.post(f"/api/v1/public/conversations/{cid}/human", headers=headers)
                assert res.status_code == 200 and res.json()["assistant_working"] is False
            else:
                operator = await staff(other, "operator")
                assert (await takeover(other, operator, cid)).status_code == 200
                assert (await reply(other, operator, cid, "I've got this.")).status_code == 201
                if how == "resolve":
                    res = await other.post(f"/api/v1/conversations/{cid}/resolve", headers=operator)
                    assert res.status_code == 200, res.text
        return None

    llm = Scripted(knowledge=window_answer, verifier=interrupt)
    async with agents(llm, **OPEN_GATE) as c:
        body = (await chat(c, headers, cid, QUESTION)).json()
        seen = await thread(c, headers, cid)
    assert body["ai_status"] == "suppressed" and body["reply"] is None
    assert "ai" not in [m["role"] for m in seen]  # never both answering
    assert not any("30 days" in m["content"] for m in seen)


async def test_human_button_is_rules_only_and_idempotent(owner: AsyncEngine) -> None:
    llm = Scripted()
    async with agents(llm) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        url = f"/api/v1/public/conversations/{cid}/human"
        assert (await c.post(url, headers=headers)).json()["owner_type"] == "human"
        assert (await c.post(url, headers=headers)).status_code == 200
        assert llm.requests == []
        stranger = await customer(c)
        assert (await c.post(url, headers=stranger)).status_code == 404
        await say(c, headers, cid, "I need help")
        operator = await staff(c, "operator")
        detail = await inbox_detail(c, operator, cid)
        assert len(detail["handoffs"]) == 1 and detail["handoffs"][0]["accepted_at"] is None
        assert detail["handoffs"][0]["summary"]["drafted_by"] == "fallback_rules"
        notices = (await c.get("/api/v1/notifications", headers=operator)).json()
        assert [n["kind"] for n in notices["items"]] == ["escalation"] and notices["unread"] == 1
        await takeover(c, operator, cid)
        assert (await inbox_detail(c, operator, cid))["handoffs"][0]["accepted_by_name"]


@pytest.mark.parametrize("stage", ["awaiting_confirmation", "awaiting_approval"])
async def test_takeover_and_release_never_revive_pending_actions(
    client: AsyncClient, owner: AsyncEngine, stage: str
) -> None:
    c = client
    headers, cid = await verified_chat(c)
    message = CANCEL if stage == "awaiting_confirmation" else REFUND_LARGE
    action = await propose(c, headers, cid, message)
    if stage == "awaiting_approval":
        assert (await confirm(c, headers, action)).status_code == 200
    operator, manager = await staff(c, "operator"), await staff(c, "manager")
    await takeover(c, operator, cid)
    assert (await reply(c, operator, cid, "I'll look after this.")).status_code == 201
    await c.post(f"/api/v1/conversations/{cid}/release", headers=operator)
    assert (await actions(c, headers, cid))[0]["state"] == "rejected"
    assert (await confirm(c, headers, action)).status_code == 409
    assert (await decide(c, manager, action)).status_code == 409
    assert await effects(owner, "cancel") == 0 and await effects(owner, "refund") == 0


# ---- notes, copilot and internal material --------------------------------------------------
async def test_notes_never_reach_customers_or_models(owner: AsyncEngine) -> None:
    llm = Scripted()
    async with agents(llm) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        await say(c, headers, cid, "hello")
        operator = await staff(c, "operator")
        note = "PRIVATE-NOTE customer sounded upset on the phone"
        assert (
            await c.post(f"/api/v1/inbox/{cid}/notes", headers=operator, json={"content": note})
        ).status_code == 201
        assert (await inbox_detail(c, operator, cid))["notes"][0]["content"] == note
        public = ""
        for path in ["messages", "actions"]:
            res = await c.get(f"/api/v1/public/conversations/{cid}/{path}", headers=headers)
            public += res.text
        res = await c.get(f"/api/v1/public/conversations/{cid}", headers=headers)
        public += res.text
        await say(c, headers, cid, "anything else?")
        copilot = await c.post(f"/api/v1/inbox/{cid}/copilot", headers=operator)
        assert copilot.status_code == 201, copilot.text
        prompts = json.dumps([r.payload for r in llm.requests])
    assert "PRIVATE-NOTE" not in public + prompts + copilot.text


async def test_copilot_suggests_but_never_sends_or_acts(
    kb: dict[str, str],
    owner: AsyncEngine,
) -> None:
    llm = Scripted(knowledge=window_answer)
    async with agents(llm, **OPEN_GATE) as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        await say(c, headers, cid, QUESTION)  # the copilot works from the latest question
        operator = await staff(c, "operator")
        counts = (
            "SELECT (SELECT count(*) FROM messages), (SELECT count(*) FROM actions), "
            "(SELECT count(*) FROM action_transitions), (SELECT version FROM conversations), "
            "(SELECT ownership_epoch FROM conversations), (SELECT count(*) FROM agent_runs)"
        )
        before = await sql(owner, counts)
        llm.requests.clear()
        res = await c.post(f"/api/v1/inbox/{cid}/copilot", headers=operator)
        assert res.status_code == 201, res.text
        body = res.json()
        assert await sql(owner, counts) == before
        assert (await actions(c, headers, cid))[0]["state"] == action["state"]
        visible = await c.get(f"/api/v1/public/conversations/{cid}/messages", headers=headers)
    assert await effects(owner, "cancel") == 0
    assert body["summary"] and body["intent"] and body["next_steps"]
    # Internal evidence is shown to staff, reaches NO model, and is not in the draft.
    assert body["internal_evidence"], body
    assert any("approval" in e["snippet"].lower() for e in body["internal_evidence"])
    prompts = json.dumps([r.payload for r in llm.requests])
    assert "Fraud signals" not in prompts and "goodwill" not in prompts
    assert "goodwill" not in body["suggested_reply"] + json.dumps(body["reply_citations"])
    assert "goodwill" not in visible.text
    assert body["reply_citations"] and "30 days" in body["suggested_reply"]
    assert all("playbook" not in c["document_title"].lower() for c in body["reply_citations"])


async def test_copilot_drafts_from_the_question_not_the_request_for_a_person(
    kb: dict[str, str],
) -> None:
    async with agents(Scripted(knowledge=window_answer), **OPEN_GATE) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        await say(c, headers, cid, QUESTION)
        await say(c, headers, cid, "I want to talk to a human")
        res = await c.post(f"/api/v1/inbox/{cid}/copilot", headers=await staff(c, "operator"))
    assert "30 days" in res.json()["suggested_reply"]


async def test_copilot_limit_and_model_failure(client: AsyncClient) -> None:
    async with agents(
        Scripted(escalation=ProviderUnavailable("boom")), rate_copilot_per_tenant_per_hour=1
    ) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        operator = await staff(c, "operator")
        url = f"/api/v1/inbox/{cid}/copilot"
        assert (await c.post(url, headers=operator)).status_code == 409  # nothing to work from
        await say(c, headers, cid, "hello")
        res = await c.post(url, headers=operator)
        assert res.status_code == 201, res.text
        assert res.json()["analysis_source"] == "fallback_rules" and res.json()["problems"]
        assert (await c.post(url, headers=operator)).status_code == 429


async def test_copying_internal_text_needs_an_explicit_acknowledgement(
    kb: dict[str, str],
    owner: AsyncEngine,
) -> None:
    async with agents(**OPEN_GATE) as c:
        headers = await customer(c)
        cid = await new_conversation(c, headers)
        await say(c, headers, cid, "hello")
        operator = await staff(c, "operator")
        await takeover(c, operator, cid)
        blocked = await reply(c, operator, cid, f"FYI: {PLAYBOOK}")
        assert blocked.status_code == 409 and "INTERNAL_CONTENT" in blocked.text
        assert PLAYBOOK not in json.dumps(await thread(c, headers, cid))
        public_copy = await reply(c, operator, cid, WINDOW)
        assert public_copy.status_code == 201, public_copy.text
        allowed = await reply(c, operator, cid, PLAYBOOK, acknowledge_internal=True)
        assert allowed.status_code == 201
    rows = await sql(
        owner,
        "SELECT detail->>'internal_content_acknowledged' FROM audit_log "
        "WHERE action = 'conversation.replied' ORDER BY created_at",
    )
    assert [r[0] for r in rows] == ["false", "true"]


async def test_related_orders_use_the_linked_customers_scope(client: AsyncClient) -> None:
    c = client
    headers, cid = await verified_chat(c)
    await say(c, headers, cid, "Where is my order A-1003? Also what about A-2002?")
    operator = await staff(c, "operator")
    res = await c.get(f"/api/v1/inbox/{cid}/orders", headers=operator)
    assert res.status_code == 200, res.text
    found = {o["order_ref"]: o for o in res.json()}
    assert found["A-1003"]["order"]["status"] == "shipped" and found["A-1003"]["sandbox"]
    assert found["A-2002"]["order"] is None  # Bob's order stays Bob's
    assert (await inbox_detail(c, operator, cid))["conversation"]["customer_email"] == (
        "alice@example.com"
    )
    anonymous = await customer(c)
    other = await new_conversation(c, anonymous)
    await say(c, anonymous, other, "Where is A-1003?")
    assert (await c.get(f"/api/v1/inbox/{other}/orders", headers=operator)).json() == []


# ---- approvals and notifications -----------------------------------------------------------
async def test_approval_queue_decision_history_and_no_double_execution(
    client: AsyncClient, owner: AsyncEngine
) -> None:
    c = client
    headers, cid = await verified_chat(c)
    action = await propose(c, headers, cid, REFUND_LARGE)
    await confirm(c, headers, action)
    manager, operator = await staff(c, "manager"), await staff(c, "operator")
    assert (await c.get("/api/v1/approvals/count", headers=manager)).json() == {"pending": 1}
    queue = (await c.get("/api/v1/approvals", headers=manager)).json()
    item = queue[0]
    assert item["order_ref"] == "A-1005" and item["amount_cents"] == 24900
    assert item["customer_email"] == "alice@example.com"
    assert "threshold" in item["requirement"] and item["checks"]
    assert item["action"]["confirmed_at"] and "demo" not in item["requirement"]
    assert "Not collected" in item["photo_evidence"]
    assert [r["id"] for r in await listing(c, manager, view="approvals")] == [cid]
    kinds = {
        n["kind"] for n in (await c.get("/api/v1/notifications", headers=manager)).json()["items"]
    }
    assert "approval" in kinds
    # Operators neither see manager-only notifications nor decide.
    assert "approval" not in (await c.get("/api/v1/notifications", headers=operator)).text
    assert (await decide(c, operator, action)).status_code == 403
    assert (await decide(c, manager, action, params_hash="0" * 64)).status_code == 409
    assert (await decide(c, manager, action)).status_code == 200
    assert (await decide(c, manager, action)).status_code in (200, 409)
    assert (await decide(c, await staff(c), action)).status_code in (200, 409)
    assert await effects(owner, "refund") == 1
    assert (await c.get("/api/v1/approvals/count", headers=manager)).json() == {"pending": 0}
    done = (await c.get("/api/v1/approvals?view=history", headers=manager)).json()[0]
    assert done["action"]["state"] == "succeeded" and done["approver_name"]
    ref = done["action"]["result"]["resource_ref"]
    assert ref and ref in (await thread(c, headers, cid))[-1]["content"]


async def test_rejection_note_is_staff_only(client: AsyncClient, owner: AsyncEngine) -> None:
    c = client
    headers, cid = await verified_chat(c)
    action = await propose(c, headers, cid, REFUND_LARGE)
    await confirm(c, headers, action)
    manager = await staff(c, "manager")
    res = await c.post(
        f"/api/v1/actions/{action['id']}/reject",
        headers=manager,
        json={"params_hash": action["params_hash"], "note": "NOTE-suspected duplicate claim"},
    )
    assert res.status_code == 200, res.text
    done = (await c.get("/api/v1/approvals?view=history", headers=manager)).json()[0]
    assert done["decision_note"] == "NOTE-suspected duplicate claim" and done["rejected_by_name"]
    public = json.dumps([await actions(c, headers, cid), await thread(c, headers, cid)])
    assert "NOTE-suspected" not in public and await effects(owner, "refund") == 0


async def test_uncertain_outcomes_notify_and_block_resolution(
    client: AsyncClient, owner: AsyncEngine
) -> None:
    c = client
    headers, cid = await verified_chat(c)
    action = await propose(c, headers, cid, REFUND_SMALL)
    await fault(c, "refund", "http_500", remaining=10)
    await confirm(c, headers, action)
    state = (await actions(c, headers, cid))[0]["state"]
    admin = await staff(c)
    items = (await c.get("/api/v1/notifications", headers=admin)).json()
    if state == "unknown_outcome":
        assert "action_problem" in {n["kind"] for n in items["items"]}
        await takeover(c, admin, cid)
        res = await c.post(f"/api/v1/conversations/{cid}/resolve", headers=admin)
        assert res.status_code == 409 and "Reconcile" in res.text
    else:
        pytest.fail(f"fault did not produce an uncertain outcome: {state}")
    ids = [n["id"] for n in items["items"]]
    url = "/api/v1/notifications/read"
    assert (await c.post(url, headers=admin, json={"ids": ids})).status_code == 204
    assert (await c.post(url, headers=admin, json={"ids": ids})).status_code == 204
    assert (await c.get("/api/v1/notifications", headers=admin)).json()["unread"] == 0
    # Read state is per person; another tenant cannot touch it.
    manager = await staff(c, "manager")
    assert (await c.get("/api/v1/notifications", headers=manager)).json()["unread"] > 0
    globex = await staff(c, "admin", "globex")
    assert (await c.get("/api/v1/notifications", headers=globex)).json()["items"] == []


# ---- widget configuration and limits -------------------------------------------------------
async def test_widget_configuration_roles_validation_and_public_view(
    client: AsyncClient,
) -> None:
    c = client
    public = await c.get("/api/v1/public/widget/wk_demo_acme/config")
    assert public.status_code == 200
    assert public.json()["allowed_origins"] == ["http://127.0.0.1:3000"]
    # Phase 8C adds two booleans: the voice setting and whether voice is available.
    assert set(public.json()) == {
        "display_name", "brand_color", "welcome_message", "position", "logo_text",
        "allowed_origins", "sandbox", "simulated", "voice_enabled", "voice_available",
    }  # fmt: skip
    assert public.json()["voice_available"] is False  # off unless an admin enables it
    assert (await c.get("/api/v1/public/widget/wk_nope/config")).status_code == 404
    globex = (await c.get("/api/v1/public/widget/wk_demo_globex/config")).json()
    assert globex["allowed_origins"] == []  # embeddable nowhere until configured
    admin = await staff(c)
    body = {
        "display_name": "Help", "brand_color": "#112233", "welcome_message": "Hi",
        "position": "left", "logo_text": "H",
        "allowed_origins": ["https://Shop.Example.com", "http://localhost:5000"],
    }  # fmt: skip
    for who in ["manager", "operator"]:
        res = await c.put("/api/v1/widget-config", headers=await staff(c, who), json=body)
        assert res.status_code == 403
    assert (await c.put("/api/v1/widget-config", json=body)).status_code == 401
    bad_origins = [
        "*", "https://*.example.com", "http://example.com", "https://example.com/path",
        "javascript:alert(1)", "https://example.com; script-src *", "https://a.com https://b.com",
        "https://user@example.com",
    ]  # fmt: skip
    for origin in bad_origins:
        res = await c.put(
            "/api/v1/widget-config", headers=admin, json={**body, "allowed_origins": [origin]}
        )
        assert res.status_code == 422, origin
    for change in [{"brand_color": "red;}"}, {"position": "top"}, {"extra": 1}]:
        res = await c.put("/api/v1/widget-config", headers=admin, json={**body, **change})
        assert res.status_code == 422, change
    saved = await c.put("/api/v1/widget-config", headers=admin, json=body)
    assert saved.status_code == 200, saved.text
    again = (await c.get("/api/v1/public/widget/wk_demo_acme/config")).json()
    assert again["allowed_origins"] == ["https://shop.example.com", "http://localhost:5000"]
    assert (await c.get("/api/v1/public/widget/wk_demo_globex/config")).json() == globex
    # An allowed origin is not a credential: it grants nothing without a session.
    res = await c.get(
        "/api/v1/public/conversations", headers={"Origin": "https://shop.example.com"}
    )
    assert res.status_code == 401


async def test_customer_message_and_conversation_limits() -> None:
    async with agents(
        rate_messages_per_session_per_minute=3, rate_conversations_per_session_per_hour=2
    ) as c:
        headers = await customer(c)
        url = "/api/v1/public/conversations"
        first = await new_conversation(c, headers)
        await new_conversation(c, headers)
        assert (await c.post(url, headers=headers)).status_code == 429
        await c.post(f"{url}/{first}/human", headers=headers)  # no model quota applies now
        codes = [(await chat(c, headers, first, f"m{i}")).status_code for i in range(4)]
        assert codes == [201, 201, 201, 429]
        other = await customer(c)
        await say(c, other, await new_conversation(c, other), "hello")


async def test_stored_html_is_returned_as_inert_text(client: AsyncClient) -> None:
    """The API stores text verbatim; the web tests check it is rendered as text."""
    c = client
    payload = '<img src=x onerror="alert(1)">'
    headers = await customer(c)
    cid = await new_conversation(c, headers)
    await say(c, headers, cid, payload)
    res = await c.get(f"/api/v1/public/conversations/{cid}/messages", headers=headers)
    assert res.headers["content-type"].startswith("application/json")
    assert res.json()[0]["content"] == payload
    operator = await login(c, "operator@acme.example", "acme")
    assert (await inbox_detail(c, operator, cid))["messages"][0]["content"] == payload


async def test_deleting_conversations_and_tenants_removes_phase5_records(
    client: AsyncClient, owner: AsyncEngine
) -> None:
    c = client
    headers = await customer(c)
    cid = await new_conversation(c, headers)
    await say(c, headers, cid, "I want to talk to a human")
    admin = await staff(c)
    await takeover(c, admin, cid)
    detail = await inbox_detail(c, admin, cid)
    await reply(c, admin, cid, "hello")
    await c.post(f"/api/v1/inbox/{cid}/notes", headers=admin, json={"content": "n"})
    await c.post(f"/api/v1/inbox/{cid}/copilot", headers=admin)
    await c.post(
        f"/api/v1/inbox/{cid}/read", headers=admin,
        json={"message_id": detail["messages"][0]["id"]},
    )  # fmt: skip
    ids = [n["id"] for n in (await c.get("/api/v1/notifications", headers=admin)).json()["items"]]
    await c.post("/api/v1/notifications/read", headers=admin, json={"ids": ids})
    tables = [
        "conversation_events", "conversation_notes", "conversation_reads", "notifications",
        "notification_reads", "copilot_drafts",
    ]  # fmt: skip
    for table in tables:
        assert (await sql(owner, f"SELECT count(*) FROM {table}"))[0][0] > 0, table
    res = await c.delete(f"/api/v1/conversations/{cid}", headers=admin)
    assert res.status_code == 204, res.text
    for table in tables:
        assert (await sql(owner, f"SELECT count(*) FROM {table}"))[0][0] == 0, table

    again = await new_conversation(c, headers)
    await say(c, headers, again, "I want to talk to a human")
    assert await delete_tenant(OWNER_URL, "acme")
    for table in [*tables, "event_counters", "conversations"]:
        assert (await sql(owner, f"SELECT count(*) FROM {table}"))[0][0] == 0, table
