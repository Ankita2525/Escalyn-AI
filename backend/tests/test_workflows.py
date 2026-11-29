"""The five Phase 4 workflows, end to end through the HTTP APIs, with the labeled MOCK model,
real Postgres and the real SANDBOX commerce service over HTTP."""

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.agents.specialists import grounded_order_ref
from tests.agent_helpers import Scripted, agents, new_conversation
from tests.helpers import customer
from tests.phase4_helpers import (
    CANCEL,
    REFUND_LARGE,
    REFUND_SMALL,
    actions,
    confirm,
    decide,
    detail,
    effects,
    fault,
    messages,
    propose,
    say,
    sql,
    staff,
    verified_chat,
)
from tests.test_agents import kb  # noqa: F401 - fixture: the Phase 2 corpus
from tests.test_knowledge import worker, worker_engine  # noqa: F401 - fixtures


# ---- A: order tracking -------------------------------------------------------------------
async def test_a_tracking_returns_verified_data_that_no_model_sees(owner: AsyncEngine) -> None:
    llm = Scripted()
    async with agents(llm) as c:
        headers, cid = await verified_chat(c)
        body = await say(c, headers, cid, "Where is my order #A-1003?")
        reply = body["reply"]["content"]
        await say(c, headers, cid, "thanks, hello")  # history is now sent to the model
    [shipment] = await sql(
        owner,
        "SELECT s.tracking_number, s.carrier FROM sandbox.sb_shipments s "
        "JOIN tenants t ON t.id = s.tenant_id WHERE t.slug='acme' AND s.order_ref='A-1003'",
    )
    assert "[SANDBOX]" in reply and shipment.tracking_number in reply and "shipped" in reply
    prompts = " ".join(r.system + r.user for r in llm.requests)
    assert shipment.tracking_number not in prompts and shipment.carrier not in prompts
    assert await sql(owner, "SELECT 1 FROM actions") == []


async def test_a_model_copies_the_customers_hash_prefix(owner: AsyncEngine) -> None:
    """Real Groq (Mac, Phase 6) sometimes returned order_ref "#A-1003" for "...track my order
    #A-1003?". The reference was dropped and the customer was asked which order they meant."""
    plan = {"operation": "track_order", "order_ref": "#A-1003", "needs_policy": False}
    async with agents(Scripted(transaction=plan)) as c:
        headers, cid = await verified_chat(c)
        body = await say(c, headers, cid, "Where is my order #A-1003?")
    assert "SBXA1003TRK" in body["reply"]["content"]
    assert "Which order do you mean" not in body["reply"]["content"]


def test_grounded_order_ref_strips_hash_but_still_requires_the_customers_text() -> None:
    message = "What is the return window, and can you track my order #A-1003?"
    assert grounded_order_ref("#A-1003", message) == "A-1003"
    assert grounded_order_ref("A-1003", message) == "A-1003"
    assert grounded_order_ref("#A-1005", message) is None  # never typed: still rejected
    assert grounded_order_ref("#", message) is None
    assert grounded_order_ref(None, message) is None


def _track(ref: str) -> dict[str, object]:
    return {"operation": "track_order", "order_ref": ref, "needs_policy": False}


async def test_hash_prefixed_reference_keeps_ownership_and_tenant_scope(owner: AsyncEngine) -> None:
    """Stripping "#" must not widen access: another customer's order (A-2001, Bob) and another
    tenant's order (G-5001, Globex) get the same "not on your account" answer as before."""
    async with agents(Scripted(transaction=[_track("#A-2001"), _track("#G-5001")])) as c:
        headers, cid = await verified_chat(c)
        bob = await say(c, headers, cid, "Where is my order #A-2001?")
        headers, cid = await verified_chat(c)
        globex = await say(c, headers, cid, "Where is my order #G-5001?")
    for body, ref in ((bob, "A-2001"), (globex, "G-5001")):
        reply = body["reply"]["content"]
        assert f"couldn't find order {ref} on your account" in reply
        assert "tracking" not in reply.lower() and "Lamp" not in reply
        assert body["ai_status"] == "handed_off"
    assert await sql(owner, "SELECT 1 FROM actions") == []


async def test_hash_prefixed_reference_still_needs_verification(owner: AsyncEngine) -> None:
    async with agents(Scripted(transaction=_track("#A-1003"))) as c:
        headers = await customer(c, "wk_demo_acme")
        cid = await new_conversation(c, headers)
        body = await say(c, headers, cid, "Where is my order #A-1003?")
    reply = body["reply"]["content"]
    assert "verify your identity" in reply and "SBXA1003TRK" not in reply


async def test_hash_prefixed_reference_must_come_from_the_customer(owner: AsyncEngine) -> None:
    """The model names an order the customer never typed: it is not looked up."""
    async with agents(Scripted(transaction=_track("#A-1003"))) as c:
        headers, cid = await verified_chat(c)
        body = await say(c, headers, cid, "Where is my order?")
    reply = body["reply"]["content"]
    assert "Which order do you mean" in reply and "SBXA1003TRK" not in reply


async def test_a_order_lookup_and_missing_reference(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        body = await say(c, headers, cid, "show me my order please")
        assert "A-1001" in body["reply"]["content"] and "A-2001" not in body["reply"]["content"]
        body = await say(c, headers, cid, "Show me the details of order #A-1001")
        assert "Ceramic Mug" in body["reply"]["content"]


# ---- B: damaged-item refund --------------------------------------------------------------
async def test_b_small_refund_needs_confirmation_then_executes_once(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, REFUND_SMALL)
        assert action["state"] == "awaiting_confirmation"
        assert action["params"]["amount_cents"] == 2400
        assert action["params"]["item_skus"] == ["MUG-01"]
        assert action["requires_approval"] is False
        assert await effects(owner, "refund") == 0
        before = (await messages(c, headers, cid))[-1]
        assert "Nothing has changed yet" in before
        res = await confirm(c, headers, action)
        assert res.status_code == 200, res.text
        done = res.json()
        assert done["state"] == "succeeded" and done["result"]["verified"] is True
        final = (await messages(c, headers, cid))[-1]
        assert "Verified: refund" in final and done["result"]["resource_ref"] in final
        full = await detail(c, done["id"])
    assert await effects(owner, "refund") == 1
    assert [t["to_state"] for t in full["transitions"]] == [
        "awaiting_confirmation", "authorized", "executing", "succeeded",
    ]  # fmt: skip
    assert {d["stage"] for d in full["decisions"]} == {"propose", "execute", "verify"}


async def test_b_refund_explains_policy_through_the_knowledge_agent(
    kb: dict[str, str],  # noqa: F811
) -> None:
    async with agents(evidence_min_similarity=0.0) as c:
        headers, cid = await verified_chat(c)
        await propose(c, headers, cid, REFUND_SMALL)
        runs = (await c.get(f"/api/v1/runs?conversation_id={cid}", headers=kb)).json()
        run = (await c.get(f"/api/v1/runs/{runs[0]['id']}", headers=kb)).json()
    delegated = [e["attrs"]["targets"] for e in run["events"] if e["name"] == "delegate"]
    assert delegated == [["transaction"], ["knowledge"]]
    assert run["outcome"] == "action_pending" and run["handoff"] is None


async def test_b_large_refund_needs_a_manager(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, REFUND_LARGE)
        assert action["requires_approval"] and action["params"]["amount_cents"] == 24900
        res = await confirm(c, headers, action)
        assert res.json()["state"] == "awaiting_approval"
        assert "manager's approval" in (await messages(c, headers, cid))[-1]
        assert await effects(owner, "refund") == 0
        res = await decide(c, await staff(c, "operator"), action)
        assert res.status_code == 403, res.text
        res = await decide(c, await staff(c, "manager"), action)
        assert res.status_code == 200, res.text
        assert res.json()["state"] == "succeeded"
    assert await effects(owner, "refund") == 1
    audit = await sql(owner, "SELECT action FROM audit_log WHERE action LIKE 'action.%'")
    assert [a.action for a in audit] == ["action.approved"]


async def test_b_rejected_approval_changes_nothing(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, REFUND_LARGE)
        await confirm(c, headers, action)
        res = await decide(c, await staff(c, "manager"), action, "reject")
        assert res.json()["state"] == "rejected"
        assert "Nothing was changed" in (await messages(c, headers, cid))[-1]
    assert await effects(owner, "refund") == 0


# ---- C: cancellation ---------------------------------------------------------------------
async def test_c_cancellation_confirm_execute_verify(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        assert action["state"] == "awaiting_confirmation" and action["type"] == "cancel_order"
        res = await confirm(c, headers, action)
        assert res.json()["state"] == "succeeded", res.text
        assert "Verified: order A-1002 is now cancelled" in (await messages(c, headers, cid))[-1]
        again = await say(c, headers, cid, CANCEL)
        assert "already cancelled" in again["reply"]["content"]
    rows = await sql(
        owner,
        "SELECT o.status FROM sandbox.sb_orders o JOIN tenants t ON t.id=o.tenant_id "
        "WHERE t.slug='acme' AND o.ref='A-1002'",
    )
    assert rows[0].status == "cancelled" and await effects(owner, "cancel") == 1


async def test_c_customer_declines(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        res = await c.post(f"/api/v1/public/actions/{action['id']}/cancel", headers=headers)
        assert res.json()["state"] == "rejected"
        assert (await confirm(c, headers, action)).status_code == 409
    assert await effects(owner, "cancel") == 0


# ---- D: escalation with a structured handoff ---------------------------------------------
async def _handoff(owner: AsyncEngine, cid: str) -> dict:
    [row] = await sql(
        owner,
        "SELECT summary FROM handoffs WHERE conversation_id = CAST(:c AS uuid) "
        "ORDER BY created_at DESC LIMIT 1",
        c=cid,
    )
    summary: dict = row.summary
    return summary


async def test_d_unauthorized_order_is_escalated_without_leaking(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        body = await say(c, headers, cid, "Please cancel my order #A-2002")  # Bob's order
        missing = await verified_chat(c)
        other = await say(c, missing[0], missing[1], "Please cancel my order #A-9999")
    assert body["ai_status"] == "handed_off"
    # Same words for "someone else's order" and "no such order".
    assert body["reply"]["content"].replace("A-2002", "X") == other["reply"]["content"].replace(
        "A-9999", "X"
    )
    assert (await _handoff(owner, cid))["reasons"] == ["order_not_accessible"]
    assert await sql(owner, "SELECT 1 FROM actions") == []
    assert await effects(owner, "cancel") == 0


async def test_d_non_damage_refund_goes_to_a_person_with_history(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        await confirm(c, headers, action)
        body = await say(c, headers, cid, "I want a refund, refund my order #A-1001")
    assert body["ai_status"] == "handed_off"
    summary = await _handoff(owner, cid)
    assert summary["reasons"] == ["refund_needs_human_review"]
    assert summary["action_history"] == ["cancel_order A-1002: succeeded"]
    assert len(summary["completed_actions"]) == 1
    assert await effects(owner, "refund") == 0


async def test_d_amount_above_the_platform_limit(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        body = await say(
            c, headers, cid, "The leather sofa on order #A-1010 arrived damaged, please refund it"
        )
    assert body["ai_status"] == "handed_off"
    assert (await _handoff(owner, cid))["reasons"] == ["above_platform_limit"]
    rows = await sql(
        owner,
        "SELECT detail FROM policy_decisions WHERE check_name = 'refund_platform_limit' "
        "AND NOT passed",
    )
    assert rows and await effects(owner, "refund") == 0


# ---- E: integration failure --------------------------------------------------------------
async def _cancel_with_fault(
    c: AsyncClient, mode: str, **extra: object
) -> tuple[dict[str, str], str, dict]:
    headers, cid = await verified_chat(c)
    action = await propose(c, headers, cid, CANCEL)
    await fault(c, "cancel", mode, **extra)
    res = await confirm(c, headers, action)
    assert res.status_code == 200, res.text
    return headers, cid, res.json()


async def test_e_commit_then_timeout_is_reconciled_not_repeated(owner: AsyncEngine) -> None:
    async with agents() as c:
        _, _, done = await _cancel_with_fault(c, "commit_then_timeout", delay_ms=2500)
        full = await detail(c, done["id"])
    assert done["state"] == "succeeded" and done["send_count"] == 1
    assert [t["to_state"] for t in full["transitions"]][-3:] == [
        "executing", "unknown_outcome", "succeeded",
    ]  # fmt: skip
    assert await effects(owner, "cancel") == 1


async def test_e_http_500_is_uncertain_then_retried_with_the_same_key(
    owner: AsyncEngine,
) -> None:
    async with agents() as c:
        headers, cid, done = await _cancel_with_fault(c, "http_500")
        assert done["state"] == "unknown_outcome"
        said = (await messages(c, headers, cid))[-1]
        assert "can't yet confirm" in said and "Verified" not in said
        manager = await staff(c, "manager")
        res = await c.post(f"/api/v1/actions/{done['id']}/reconcile", headers=manager)
        assert res.json()["state"] == "unknown_outcome" and res.json()["send_count"] == 1
        operator = await staff(c, "operator")
        res = await c.post(f"/api/v1/actions/{done['id']}/retry", headers=operator)
        assert res.status_code == 403
        res = await c.post(f"/api/v1/actions/{done['id']}/retry", headers=manager)
        assert res.json()["state"] == "succeeded", res.text
        assert res.json()["send_count"] == 2
    assert await effects(owner, "cancel") == 1
    keys = await sql(owner, "SELECT key FROM sandbox.sb_idempotency")
    assert len(keys) == 1
    assert (await _handoff(owner, cid))["reasons"] == ["action_outcome_unknown"]


async def test_e_late_commit_after_timeout(owner: AsyncEngine) -> None:
    """The commerce system commits AFTER we gave up and after the first lookup."""
    import asyncio

    async with agents() as c:
        _, _, done = await _cancel_with_fault(c, "delay", delay_ms=2500)
        assert done["state"] == "unknown_outcome"
        await asyncio.sleep(2)
        manager = await staff(c, "manager")
        res = await c.post(f"/api/v1/actions/{done['id']}/retry", headers=manager)
        assert res.json()["state"] == "succeeded", res.text
        assert res.json()["send_count"] == 1  # reconciliation found it; nothing re-sent
    assert await effects(owner, "cancel") == 1


async def test_e_read_outage_never_invents_an_answer(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        await fault(c, "read", "unavailable", remaining=2)  # GETs are tried twice
        body = await say(c, headers, cid, "Where is my order #A-1003?")
    assert body["ai_status"] == "handed_off"
    assert "no verified information" in body["reply"]["content"]
    assert (await _handoff(owner, cid))["reasons"] == ["integration_unavailable"]


async def test_e_outage_before_sending_fails_cleanly(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, CANCEL)
        await fault(c, "read", "unavailable", remaining=2)
        res = await confirm(c, headers, action)
        assert res.json()["state"] == "failed"
        assert res.json()["error_code"] == "preflight_unavailable"
        assert res.json()["send_count"] == 0
        assert "nothing was sent" in (await messages(c, headers, cid))[-1]
    assert await effects(owner, "cancel") == 0


async def test_support_ticket_executes_without_confirmation(owner: AsyncEngine) -> None:
    async with agents() as c:
        headers, cid = await verified_chat(c)
        await say(c, headers, cid, "Please open a support ticket about order #A-1003")
        [action] = await actions(c, headers, cid)
        assert action["type"] == "create_support_ticket" and action["state"] == "succeeded"
        assert "Verified: support ticket" in (await messages(c, headers, cid))[-1]
    assert await effects(owner, "ticket") == 1
