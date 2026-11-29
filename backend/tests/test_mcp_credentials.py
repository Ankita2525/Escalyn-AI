"""Phase 8A: scoped MCP credentials are enforced by the BACKEND.

Every test talks to the HTTP API directly, i.e. it bypasses the MCP server on purpose: what the
backend refuses here, no MCP client or hand-written HTTP call can do with a credential."""

# ruff: noqa: F811  (pytest fixtures imported from another test module)
import hashlib
import json
import re
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.mcp import MCP_ROUTES, PREFIX, PROFILES
from tests.agent_helpers import Scripted, agents, new_conversation
from tests.helpers import customer
from tests.phase4_helpers import (
    REFUND_LARGE,
    confirm,
    decide,
    propose,
    say,
    sql,
    staff,
    verified_chat,
)

API = "/api/v1"


async def issue(
    c: AsyncClient, who: dict[str, str], profile: str = "staff-read", hours: int | None = None
) -> tuple[str, dict[str, Any]]:
    body: dict[str, Any] = {"name": f"test {profile}", "profile": profile}
    if hours:
        body["expires_in_hours"] = hours
    res = await c.post(f"{API}/mcp/credentials", headers=who, json=body)
    assert res.status_code == 201, res.text
    data = res.json()
    return data["secret"], data["credential"]


def absent(secret: str, text: str, where: str) -> None:
    """Like `assert secret not in text`, but a failure never prints the credential (pytest's
    assertion rewriting would show both values)."""
    if secret in text or secret[len(PREFIX) :] in text:
        raise AssertionError(f"an MCP credential appears in {where}")


def well_formed(secret: str) -> None:
    if not (secret.startswith(PREFIX) and len(secret) >= len(PREFIX) + 43):
        raise AssertionError("unexpected credential format")


def bearer(secret: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}", **extra}


async def audit_rows(owner: AsyncEngine, credential_id: str) -> list[Any]:
    return await sql(
        owner,
        "SELECT action, detail FROM audit_log WHERE detail->>'credential_id' = :c "
        "ORDER BY created_at, id",
        c=credential_id,
    )


# ---- issuance, storage, one-time display ---------------------------------------------------
async def test_secret_is_shown_once_and_only_its_hash_is_stored(owner: AsyncEngine) -> None:
    async with agents() as c:
        admin = await staff(c, "admin")
        res = await c.post(f"{API}/mcp/credentials", headers=admin,
                           json={"name": "laptop", "profile": "staff-read"})  # fmt: skip
        assert res.status_code == 201 and res.headers["cache-control"] == "no-store"
        secret, cred = res.json()["secret"], res.json()["credential"]
        listed = (await c.get(f"{API}/mcp/credentials", headers=admin)).text
    well_formed(secret)
    assert cred["scopes"] == sorted(PROFILES["staff-read"]) and cred["status"] == "active"
    absent(secret, listed, "the credential list")
    assert cred["display_prefix"] in listed
    [row] = await sql(owner, "SELECT * FROM mcp_credentials")
    stored = json.dumps([str(v) for v in row])
    absent(secret, stored, "the stored credential row")
    assert row.secret_hash == hashlib.sha256(secret.encode()).hexdigest()
    absent(secret, json.dumps([str(r) for r in await sql(owner, "SELECT * FROM audit_log")]),
           "the audit log")  # fmt: skip


@pytest.mark.parametrize(
    "body",
    [
        {"name": "x", "profile": "admin"},
        {"name": "x", "profile": "staff-read", "scopes": ["inbox:read", "actions:approve"]},
        {"name": "x", "profile": "staff-read", "tenant_id": str(uuid4())},
        {"name": "x", "profile": "staff-read", "user_id": str(uuid4())},
        {"name": "", "profile": "staff-read"},
        {"name": "x", "profile": "staff-read", "expires_in_hours": 0},
        {"name": "x", "profile": "staff-read", "expires_in_hours": 721},
    ],
)
async def test_issuing_rejects_escalation_and_bad_input(body: dict[str, Any]) -> None:
    async with agents() as c:
        res = await c.post(f"{API}/mcp/credentials", headers=await staff(c, "admin"), json=body)
    assert res.status_code == 422, res.text


async def test_active_credentials_per_user_are_capped() -> None:
    async with agents(mcp_max_active_per_user=2) as c:
        who = await staff(c, "operator")
        await issue(c, who)
        await issue(c, who)
        res = await c.post(f"{API}/mcp/credentials", headers=who,
                           json={"name": "third", "profile": "staff-read"})  # fmt: skip
    assert res.status_code == 409


async def test_mcp_credentials_cannot_manage_credentials() -> None:
    async with agents() as c:
        secret, cred = await issue(c, await staff(c, "admin"), "staff-ops")
        for method, path, body in [
            ("POST", f"{API}/mcp/credentials", {"name": "x", "profile": "staff-ops"}),
            ("GET", f"{API}/mcp/credentials", None),
            ("POST", f"{API}/mcp/credentials/{cred['id']}/revoke", None),
        ]:
            res = await c.request(method, path, headers=bearer(secret), json=body)
            assert res.status_code == 403, (method, path)


# ---- authentication ----------------------------------------------------------------------
async def test_whoami_and_non_interchangeable_credentials() -> None:
    async with agents() as c:
        manager = await staff(c, "manager")
        secret, cred = await issue(c, manager, "staff-read")
        me = await c.get(f"{API}/mcp/whoami", headers=bearer(secret))
        assert me.status_code == 200
        body = me.json()
        assert (body["tenant_name"], body["role"], body["profile"]) == (
            "Acme Store", "manager", "staff-read",
        )  # fmt: skip
        assert body["credential_id"] == cred["id"]
        absent(secret, me.text, "the whoami response")
        # A staff session is not an MCP credential, and an MCP credential is not a customer token.
        assert (await c.get(f"{API}/mcp/whoami", headers=manager)).status_code == 403
        shopper = await customer(c)
        assert (await c.get(f"{API}/mcp/whoami", headers=shopper)).status_code == 401
        assert (
            await c.get(f"{API}/public/conversations", headers=bearer(secret))
        ).status_code == 401
        # ... nor a staff session on routes outside the MCP allow-list.
        assert (await c.get(f"{API}/me", headers=bearer(secret))).status_code == 403


@pytest.mark.parametrize(
    "token",
    [PREFIX, PREFIX + "x", PREFIX + "A" * 43, "ESK_MCP_" + "A" * 43, PREFIX + "A" * 43 + " junk",
     "eyJhbGciOiJIUzI1NiJ9.e30.c2ln", "", "Bearer"],
)  # fmt: skip
async def test_invalid_and_malformed_credentials_are_refused(token: str) -> None:
    async with agents() as c:
        await issue(c, await staff(c, "admin"))  # a real one exists; these must not match it
        res = await c.get(f"{API}/inbox", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 401


async def test_expired_and_revoked_credentials_stop_working(owner: AsyncEngine) -> None:
    async with agents() as c:
        admin = await staff(c, "admin")
        expiring, cred1 = await issue(c, admin)
        revoked, cred2 = await issue(c, admin)
        assert (await c.get(f"{API}/inbox", headers=bearer(expiring))).status_code == 200
        await sql(
            owner,
            "UPDATE mcp_credentials SET created_at = now() - interval '2 hours', "
            "expires_at = now() - interval '1 hour' WHERE id = :i",
            i=cred1["id"],
        )
        assert (await c.get(f"{API}/inbox", headers=bearer(expiring))).status_code == 401
        res = await c.post(f"{API}/mcp/credentials/{cred2['id']}/revoke", headers=admin)
        assert res.status_code == 200 and res.json()["status"] == "revoked"
        assert (await c.get(f"{API}/inbox", headers=bearer(revoked))).status_code == 401
    reasons = [r.detail.get("reason") for r in await audit_rows(owner, cred1["id"])]
    assert "expired" in reasons
    assert "revoked" in [r.detail.get("reason") for r in await audit_rows(owner, cred2["id"])]


async def test_only_the_owner_or_an_admin_can_revoke() -> None:
    async with agents() as c:
        manager = await staff(c, "manager")
        _, cred = await issue(c, manager)
        operator = await staff(c, "operator")
        url = f"{API}/mcp/credentials/{cred['id']}/revoke"
        assert (await c.post(url, headers=operator)).status_code == 404  # not even visible
        listed = (await c.get(f"{API}/mcp/credentials", headers=operator)).json()
        assert cred["id"] not in [x["id"] for x in listed]
        admin_list = (await c.get(f"{API}/mcp/credentials", headers=await staff(c, "admin"))).json()
        assert cred["id"] in [x["id"] for x in admin_list]
        assert (await c.post(url, headers=await staff(c, "admin"))).status_code == 200


# ---- deny by default ----------------------------------------------------------------------
def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", lambda m: "wk_demo_acme" if "key" in m.group() else str(uuid4()),
                  path)  # fmt: skip


async def test_every_route_outside_the_allow_list_refuses_mcp_credentials() -> None:
    """Exhaustive: every API operation of the running app (from its own OpenAPI schema). A route
    not in MCP_ROUTES must give an MCP credential nothing an anonymous caller would not get."""
    async with agents() as c:
        secret, _ = await issue(c, await staff(c, "admin"), "staff-ops")  # broadest profile
        app = c._transport.app  # type: ignore[attr-defined]
        allowed = {(method, path) for (method, _), (_, path) in MCP_ROUTES.items()}
        checked = 0
        for path, operations in app.openapi()["paths"].items():
            if not path.startswith(API):
                continue
            for method in (m.upper() for m in operations):
                if (method, path) in allowed:
                    continue
                url = _concrete(path)
                anonymous = await c.request(method, url, json={})
                with_mcp = await c.request(method, url, headers=bearer(secret), json={})
                checked += 1
                if anonymous.status_code in (401, 403):
                    assert with_mcp.status_code in (401, 403), (method, path)
                else:  # public route: the credential must not change the outcome
                    assert with_mcp.status_code == anonymous.status_code, (method, path)
        assert checked > 60  # the sweep really covered the API


FORBIDDEN = [
    ("POST", "/actions/{action_id}/approve"), ("POST", "/actions/{action_id}/reject"),
    ("POST", "/actions/{action_id}/{operation}"), ("POST", "/public/actions/{action_id}/confirm"),
    ("POST", "/public/actions/{action_id}/cancel"),
    ("POST", "/conversations/{conversation_id}/takeover"),
    ("POST", "/conversations/{conversation_id}/release"),
    ("POST", "/inbox/{conversation_id}/messages"), ("DELETE", "/documents/{document_id}"),
    ("DELETE", "/conversations/{conversation_id}"), ("PATCH", "/members/{member_id}"),
    ("DELETE", "/members/{member_id}"), ("POST", "/members"), ("PUT", "/widget-config"),
    ("PUT", "/sandbox/faults"), ("POST", "/runs/{run_id}/resume"), ("POST", "/documents"),
    ("GET", "/sandbox/outbox"), ("POST", "/auth/dev/login"),
]  # fmt: skip


def test_the_allow_list_has_no_prohibited_route_and_no_stale_entry() -> None:
    import importlib

    from app.main import create_app

    paths = create_app().openapi()["paths"]
    allowed = {(method, path) for (method, _), (_, path) in MCP_ROUTES.items()}
    for method, path in FORBIDDEN:
        assert (method, API + path) not in allowed, path
        assert method.lower() in paths[API + path], path  # the forbidden route really exists
    for (method, endpoint), (scope, path) in MCP_ROUTES.items():
        module, _, name = endpoint.rpartition(".")
        assert callable(getattr(importlib.import_module(module), name)), endpoint
        assert method.lower() in paths[path], (method, path)
        assert scope == "session" or any(scope in s for s in PROFILES.values()), scope
    assert {s for s in PROFILES["staff-read"]} < PROFILES["staff-ops"]


# ---- scopes, roles, tenants -----------------------------------------------------------------
async def test_scope_and_current_role_both_apply(owner: AsyncEngine) -> None:
    async with agents() as c:
        manager = await staff(c, "manager")
        read, _ = await issue(c, manager, "staff-read")
        headers, cid = await verified_chat(c)
        await say(c, headers, cid, "hello")
        note = {"content": "internal"}
        res = await c.post(f"{API}/inbox/{cid}/notes", headers=bearer(read), json=note)
        assert res.status_code == 403  # staff-read has no notes:write
        assert (await c.get(f"{API}/analytics", headers=bearer(read))).status_code == 200
        # Downgrade the issuing user: the role check uses the CURRENT role on every request.
        members = (await c.get(f"{API}/members", headers=await staff(c, "admin"))).json()
        member = next(m for m in members if m["email"] == "manager@acme.example")
        res = await c.patch(f"{API}/members/{member['id']}", headers=await staff(c, "admin"),
                            json={"role": "operator"})  # fmt: skip
        assert res.status_code == 200, res.text
        assert (await c.get(f"{API}/analytics", headers=bearer(read))).status_code == 403
        assert (await c.get(f"{API}/inbox", headers=bearer(read))).status_code == 200
        assert (await c.get(f"{API}/mcp/whoami", headers=bearer(read))).json()["role"] == "operator"


async def test_removing_the_membership_deletes_the_credential(owner: AsyncEngine) -> None:
    async with agents() as c:
        secret, cred = await issue(c, await staff(c, "operator"))
        admin = await staff(c, "admin")
        members = (await c.get(f"{API}/members", headers=admin)).json()
        member = next(m for m in members if m["email"] == "operator@acme.example")
        assert (await c.delete(f"{API}/members/{member['id']}", headers=admin)).status_code == 204
        assert (await c.get(f"{API}/inbox", headers=bearer(secret))).status_code == 401
    assert await sql(owner, "SELECT 1 FROM mcp_credentials WHERE id = :i", i=cred["id"]) == []


async def test_tenant_is_pinned_and_forged_headers_change_nothing() -> None:
    async with agents() as c:
        secret, _ = await issue(c, await staff(c, "admin"), "staff-ops")
        globex_admin = await staff(c, "admin", "globex")
        g_headers = await customer(c, "wk_demo_globex")
        g_cid = await new_conversation(c, g_headers)
        await say(c, g_headers, g_cid, "hello")
        forged = bearer(secret, **{"X-Tenant-Id": globex_admin["X-Tenant-Id"]})
        assert (await c.get(f"{API}/inbox", headers=forged)).status_code == 403
        # Cross-tenant references by id: invisible.
        assert (await c.get(f"{API}/inbox/{g_cid}", headers=bearer(secret))).status_code == 404
        res = await c.post(f"{API}/inbox/{g_cid}/notes", headers=bearer(secret),
                           json={"content": "x"})  # fmt: skip
        assert res.status_code == 404
        listed = (await c.get(f"{API}/inbox?view=all", headers=bearer(secret))).json()
        assert g_cid not in [i["id"] for i in listed]
        # Headers that might look like markers of trust do nothing.
        tricks = {
            "X-Escalyn-Client": "dashboard", "X-User-Role": "admin",
            "X-Forwarded-For": "127.0.0.1", "X-Tenant-Role": "admin", "X-MCP": "false",
        }  # fmt: skip
        assert (await c.get(f"{API}/me", headers=bearer(secret, **tricks))).status_code == 403
        res = await c.get(f"{API}/members", headers=bearer(secret, **tricks))
        assert res.status_code == 403


# ---- prohibited operations and safeguards ---------------------------------------------------
async def test_financial_and_customer_facing_mutations_are_refused(owner: AsyncEngine) -> None:
    async with agents() as c:
        ops, _ = await issue(c, await staff(c, "admin"), "staff-ops")
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, REFUND_LARGE)
        assert (await confirm(c, headers, action)).status_code == 200  # awaiting approval
        h = bearer(ops)
        attempts = [
            ("POST", f"/actions/{action['id']}/approve", {"params_hash": action["params_hash"]}),
            ("POST", f"/actions/{action['id']}/reject", {"params_hash": action["params_hash"]}),
            ("POST", f"/actions/{action['id']}/retry", {}),
            ("POST", f"/actions/{action['id']}/reconcile", {}),
            (
                "POST",
                f"/public/actions/{action['id']}/confirm",
                {"params_hash": action["params_hash"]},
            ),
            ("POST", f"/public/actions/{action['id']}/cancel", {}),
            ("POST", f"/inbox/{cid}/messages", {"content": "hello from a model"}),
            ("POST", f"/conversations/{cid}/takeover", {}),
            ("POST", f"/conversations/{cid}/release", {}),
            ("DELETE", f"/conversations/{cid}", None),
        ]
        for method, path, body in attempts:
            res = await c.request(method, API + path, headers=h, json=body)
            assert res.status_code in (401, 403), (method, path, res.status_code)
        # Nothing changed: the action still waits for a person; no staff message was sent.
        [state] = await sql(owner, "SELECT state FROM actions WHERE id = :i", i=action["id"])
        assert state.state == "awaiting_approval"
        staff_msgs = await sql(owner, "SELECT 1 FROM messages WHERE role = 'operator'")
        assert staff_msgs == []
        # The human path still works.
        assert (await decide(c, await staff(c, "manager"), action)).status_code == 200


async def test_internal_notes_and_drafts_never_reach_the_customer(owner: AsyncEngine) -> None:
    async with agents(Scripted()) as c:  # labelled mock: no provider quota
        ops, _ = await issue(c, await staff(c, "operator"), "staff-ops")
        headers, cid = await verified_chat(c)
        await say(c, headers, cid, "I want to talk to a human")
        before = (await c.get(f"{API}/public/conversations/{cid}/messages", headers=headers)).json()
        res = await c.post(f"{API}/inbox/{cid}/notes", headers=bearer(ops),
                           json={"content": "NOTE-from-mcp"})  # fmt: skip
        assert res.status_code == 201
        draft = await c.post(f"{API}/inbox/{cid}/copilot", headers=bearer(ops))
        assert draft.status_code == 201, draft.text
        after = await c.get(f"{API}/public/conversations/{cid}/messages", headers=headers)
        detail = (await c.get(f"{API}/inbox/{cid}", headers=bearer(ops))).json()
    assert after.json() == before  # nothing new for the customer: no note, no draft
    assert "NOTE-from-mcp" not in after.text
    assert "NOTE-from-mcp" in [n["content"] for n in detail["notes"]]


async def test_rate_limit_per_credential(owner: AsyncEngine) -> None:
    async with agents(mcp_rate_limit_per_minute=3) as c:
        admin = await staff(c, "admin")
        secret, cred = await issue(c, admin)
        other, _ = await issue(c, admin)
        codes = [
            (await c.get(f"{API}/inbox", headers=bearer(secret))).status_code for _ in range(5)
        ]
        assert codes == [200, 200, 200, 429, 429]
        assert (
            await c.get(f"{API}/inbox", headers=bearer(other))
        ).status_code == 200  # per credential
    assert "rate_limited" in [r.detail.get("reason") for r in await audit_rows(owner, cred["id"])]


async def test_audit_trail_is_complete_and_holds_no_secret(
    owner: AsyncEngine, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    async with agents() as c:
        admin = await staff(c, "admin")
        secret, cred = await issue(c, admin)
        await c.get(f"{API}/inbox", headers=bearer(secret))  # allowed
        await c.get(f"{API}/members", headers=bearer(secret))  # not allowed
        await c.post(f"{API}/mcp/credentials/{cred['id']}/revoke", headers=admin)
        await c.get(f"{API}/inbox", headers=bearer(secret))  # after revoke
    rows = await audit_rows(owner, cred["id"])
    assert [(r.action, r.detail.get("reason")) for r in rows] == [
        ("mcp.credential.issued", None),
        ("mcp.request", None),
        ("mcp.denied", "endpoint_not_allowed"),
        ("mcp.credential.revoked", None),
        ("mcp.denied", "revoked"),
    ]
    assert (
        rows[1].detail["route"] == "GET /api/v1/inbox" and rows[1].detail["scope"] == "inbox:read"
    )
    everything = json.dumps([r.detail for r in rows]) + caplog.text + "".join(capsys.readouterr())
    absent(secret, everything, "audit details, logs or captured output")
    [row] = await sql(owner, "SELECT last_used_at FROM mcp_credentials WHERE id = :i", i=cred["id"])
    assert row.last_used_at is not None


async def test_a_member_of_two_tenants_cannot_redirect_a_credential() -> None:
    """The case the tenant pin exists for: the issuing user ALSO belongs to Globex, so only the
    pin (not the membership check) stops an Acme credential from acting in Globex."""
    async with agents() as c:
        globex_admin = await staff(c, "admin", "globex")
        member = {"email": "manager@acme.example", "name": "M", "role": "admin"}
        res = await c.post(f"{API}/members", headers=globex_admin, json=member)
        assert res.status_code == 201, res.text
        secret, _ = await issue(c, await staff(c, "manager"), "staff-read")  # issued in Acme
        forged = bearer(secret, **{"X-Tenant-Id": globex_admin["X-Tenant-Id"]})
        assert (await c.get(f"{API}/inbox", headers=forged)).status_code == 403
        assert (await c.get(f"{API}/analytics", headers=forged)).status_code == 403
        me = (await c.get(f"{API}/mcp/whoami", headers=bearer(secret))).json()
        assert me["tenant_name"] == "Acme Store"


# ---- what the backend itself returns to an MCP credential (adapter bypassed) ---------------
async def test_direct_http_with_an_mcp_credential_gets_minimised_data(owner: AsyncEngine) -> None:
    """The adapter's output filters are not the boundary: the API itself must withhold customer
    emails and verified account data (sensitive messages, tracking numbers) from MCP credentials,
    while a normal staff session still sees them."""
    async with agents() as c:
        manager = await staff(c, "manager")
        ops, _ = await issue(c, manager, "staff-ops")
        headers, cid = await verified_chat(c)  # alice@example.com
        await say(c, headers, cid, "Where is my order #A-1003?")  # reply holds SBXA1003TRK
        action = await propose(c, headers, cid, REFUND_LARGE)
        assert (await confirm(c, headers, action)).status_code == 200  # awaiting approval
        [run] = (await c.get(f"{API}/runs?conversation_id={cid}", headers=manager)).json()[:1]
        paths = [
            "/inbox?view=all", f"/inbox/{cid}", f"/inbox/{cid}/orders", "/actions",
            f"/actions/{action['id']}", "/approvals", f"/runs?conversation_id={cid}",
            f"/runs/{run['id']}", "/analytics?window=all",
        ]  # fmt: skip
        mcp_bodies, staff_bodies = {}, {}
        for path in paths:
            res = await c.get(API + path, headers=bearer(ops))
            assert res.status_code == 200, (path, res.status_code)
            mcp_bodies[path] = res.text
            staff_bodies[path] = (await c.get(API + path, headers=manager)).text
    for path, body in mcp_bodies.items():
        assert "alice@example.com" not in body, path
        assert "SBXA1003TRK" not in body, path
    # Sensitive messages are withheld by the backend, with an explanation.
    assert "[withheld: verified account data" in mcp_bodies[f"/inbox/{cid}"]
    # The dashboard (staff session) is unchanged.
    assert "alice@example.com" in staff_bodies["/inbox?view=all"]
    assert "SBXA1003TRK" in staff_bodies[f"/inbox/{cid}"]


def test_leak_checks_never_print_the_secret() -> None:
    fake = PREFIX + "Q" * 43  # not a real credential; stands in for one
    with pytest.raises(AssertionError) as caught:
        absent(fake, f"log line: {fake}", "a log")
    if fake in str(caught.value) or fake[len(PREFIX) :] in str(caught.value):
        raise AssertionError("the leak check itself printed the credential")
    with pytest.raises(AssertionError) as caught:
        well_formed("esk_mcp_short")
    if "esk_mcp_short" in str(caught.value):
        raise AssertionError("the format check printed its input")
