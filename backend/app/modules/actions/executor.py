"""The only code that sends a mutation. Three separate steps, no transaction around HTTP:

  1. read fresh facts from the commerce system (no transaction open)
  2. short transaction: revalidate EVERYTHING, then claim authorized -> executing
  3. send once with the action's stable idempotency key, re-read the resource, and only then
     record 'succeeded'

If the outcome of a send is not known, the action becomes `unknown_outcome` and is reconciled
by looking up the same key. It is never blindly sent again.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import set_context
from app.models import Action, Conversation, Customer, Membership
from app.modules.actions.policy import Check, Decision, Facts, PolicyConfig, evaluate, params_hash
from app.modules.actions.store import (
    SYSTEM,
    Actor,
    lock_action,
    ownership_intact,
    record_decision,
    transition,
    utcnow,
    verified_identity,
)
from app.modules.integrations.commerce import (
    CommerceError,
    CommerceNotFound,
    CommerceNotSent,
    CommerceRejected,
    CommerceUnavailable,
    CustomerScope,
    Eligibility,
    HttpCommerceAdapter,
    Order,
    Receipt,
)

RESOURCE_TYPE = {"cancel_order": "order", "request_refund": "refund",
                 "create_support_ticket": "ticket"}  # fmt: skip


@dataclass(frozen=True)
class Engine:
    settings: Settings
    sessions: async_sessionmaker[AsyncSession]
    commerce: HttpCommerceAdapter


@dataclass(frozen=True)
class Snapshot:
    id: UUID
    state: str
    type: str
    params: dict[str, Any]
    key: str
    scope: CustomerScope
    lease_expired: bool


async def snapshot(engine: Engine, tenant_id: UUID, action_id: UUID) -> Snapshot | None:
    async with engine.sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        row = (
            await db.execute(
                select(Action, Customer.external_ref)
                .join(
                    Customer,
                    (Customer.tenant_id == Action.tenant_id) & (Customer.id == Action.customer_id),
                )
                .where(Action.tenant_id == tenant_id, Action.id == action_id)
            )
        ).first()
        if row is None:
            return None
        action, customer_ref = row
        expired = bool(action.exec_lease_expires_at and action.exec_lease_expires_at <= utcnow())
        return Snapshot(
            action.id, action.state, action.type, dict(action.params), action.idempotency_key,
            CustomerScope(tenant_id=tenant_id, customer_ref=customer_ref), expired,
        )  # fmt: skip


async def _facts_from_commerce(
    engine: Engine, snap: Snapshot
) -> tuple[Order | None, Eligibility | None]:
    ref = snap.params.get("order_ref")
    if ref is None:
        return None, None
    try:
        order = await engine.commerce.get_order(snap.scope, ref)
        eligibility = None
        if snap.type == "request_refund":
            eligibility = await engine.commerce.refund_eligibility(
                snap.scope, ref, snap.params["item_skus"]
            )
    except CommerceNotFound:
        return None, None  # the ownership check will fail
    return order, eligibility


def _revalidate(
    engine: Engine,
    conversation: Conversation,
    action: Action,
    identity_ref: str | None,
    approver_role: str | None,
    retrying: bool,
    order: Order | None,
    eligibility: Eligibility | None,
) -> Decision:
    """Authorization is checked again immediately before sending: after any interruption,
    recovery, role change or takeover, an earlier "yes" may no longer hold."""
    if retrying:  # a named staff member is authorizing this exact send right now
        fenced = conversation.status != "resolved"
    else:
        fenced = ownership_intact(conversation, action)
    digest = params_hash(
        action.tenant_id, action.customer_id, action.type, action.resource_id, action.params
    )
    confirmed = not action.requires_confirmation or action.confirmed_params_hash == digest
    approved = not action.requires_approval or (
        action.approved_params_hash == digest and approver_role in ("admin", "manager")
    )
    gates = [
        Check("conversation_ownership", fenced, None if fenced else "human_takeover"),
        Check(
            "parameters_unchanged",
            digest == action.params_hash,
            None if digest == action.params_hash else "parameters_changed",
        ),  # fmt: skip
        Check("customer_confirmation", confirmed, None if confirmed else "missing_confirmation"),
        Check("human_approval", approved, None if approved else "missing_approval"),
    ]
    if not all(c.passed for c in gates):
        return Decision(tuple(gates))
    decision = evaluate(
        Facts(
            tenant_matches=conversation.tenant_id == action.tenant_id,
            identity_verified=identity_ref is not None,
            customer_ref=identity_ref,
            action_type=action.type,
            params=action.params,
            order=order,
            eligibility=eligibility,
        ),
        PolicyConfig.from_settings(engine.settings),
    )
    checks = [*gates, *decision.checks]
    if decision.allowed and decision.requires_approval and not action.requires_approval:
        checks.append(Check("approval_still_sufficient", False, "missing_approval"))
    return Decision(tuple(checks))


async def _claim(
    engine: Engine,
    snap: Snapshot,
    order: Order | None,
    eligibility: Eligibility | None,
    retry_by: UUID | None,
) -> str | None:
    """Returns the execution token if THIS caller may send."""
    tenant = snap.scope.tenant_id
    expected = "unknown_outcome" if retry_by else "authorized"
    async with engine.sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant, audience="staff")
        locked = await lock_action(db, tenant, snap.id)
        if locked is None or locked[1].state != expected:
            return None  # someone else claimed it, or it was withdrawn
        conversation, action = locked
        if action.send_count >= engine.settings.action_max_sends:
            return None
        identity = await verified_identity(db, tenant, action.session_id)
        ref = (
            identity.customer_ref
            if identity and identity.customer_id == action.customer_id
            else None
        )
        role = None
        if action.approved_by:
            role = await db.scalar(
                select(Membership.role).where(
                    Membership.tenant_id == tenant, Membership.user_id == action.approved_by
                )
            )
        decision = _revalidate(
            engine, conversation, action, ref, role, retry_by is not None, order, eligibility
        )
        record_decision(
            db, decision, tenant_id=tenant, conversation_id=conversation.id, run_id=action.run_id,
            action_id=action.id, stage="execute", operation=action.type,
        )  # fmt: skip
        if not decision.allowed:
            # On a retry an earlier send may still land, so it must NOT become "rejected".
            if not retry_by:
                await transition(
                    db, action, "rejected", SYSTEM, decision.reason, error_code=decision.reason
                )
            return None
        if retry_by:
            await transition(
                db, action, "authorized", Actor("user", str(retry_by)), "retry_same_key",
                retry_authorized_by=retry_by, retry_epoch=conversation.ownership_epoch,
            )  # fmt: skip
        token = uuid4().hex
        claimed = await transition(
            db, action, "executing", SYSTEM, "send", exec_token=token,
            send_count=action.send_count + 1, error_code=None,
            exec_lease_expires_at=utcnow()
            + timedelta(seconds=engine.settings.action_exec_lease_seconds),
        )  # fmt: skip
        return token if claimed else None


async def _settle(
    engine: Engine,
    snap: Snapshot,
    expected: str,
    to_state: str,
    reason: str,
    *,
    token: str | None = None,
    result: dict[str, Any] | None = None,
    verification: Check | None = None,
) -> None:
    """Record an outcome, but only if nobody else has moved the action meanwhile."""
    tenant = snap.scope.tenant_id
    async with engine.sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant)
        locked = await lock_action(db, tenant, snap.id)
        if locked is None:
            return
        conversation, action = locked
        if action.state != expected or (token and action.exec_token != token):
            return
        if verification:
            record_decision(
                db, Decision((verification,)), tenant_id=tenant, conversation_id=conversation.id,
                run_id=action.run_id, action_id=action.id, stage="verify", operation=action.type,
            )  # fmt: skip
        values: dict[str, Any] = {
            "error_code": None if to_state == "succeeded" else reason,
            "exec_token": None,
            "exec_lease_expires_at": None,
        }
        if result is not None:
            values["result"] = result
        if to_state == expected:  # no state change: just note why it is still uncertain
            for name, value in values.items():
                setattr(action, name, value)
            return
        await transition(db, action, to_state, SYSTEM, reason, **values)


async def _send(engine: Engine, snap: Snapshot) -> Receipt:
    if snap.type == "cancel_order":
        return await engine.commerce.cancel_order(snap.scope, snap.params["order_ref"], snap.key)
    if snap.type == "request_refund":
        body = {k: snap.params[k] for k in ("order_ref", "item_skus", "amount_cents", "reason")}
        return await engine.commerce.create_refund(snap.scope, body, snap.key)
    body = {k: snap.params[k] for k in ("order_ref", "subject")}
    return await engine.commerce.create_ticket(snap.scope, body, snap.key)


async def verify(
    engine: Engine, snap: Snapshot, resource_ref: str
) -> tuple[bool, str, dict[str, Any]]:
    """Post-action verification: re-read the affected record and compare it with what was
    authorized. A mutation's own success response is not enough."""
    p = snap.params
    try:
        if snap.type == "cancel_order":
            order = await engine.commerce.get_order(snap.scope, p["order_ref"])
            ok = resource_ref == p["order_ref"] and order.status == "cancelled"
            seen: dict[str, Any] = {"order_status": order.status}
        elif snap.type == "request_refund":
            refund = await engine.commerce.get_refund(snap.scope, resource_ref)
            ok = (
                refund.order_ref == p["order_ref"]
                and refund.amount_cents == p["amount_cents"]
                and refund.currency == p["currency"]
                and refund.status == "succeeded"
            )
            seen = {"refund_status": refund.status, "amount_cents": refund.amount_cents}
        else:
            ticket = await engine.commerce.get_ticket(snap.scope, resource_ref)
            ok = ticket.order_ref == p["order_ref"] and ticket.subject == p["subject"]
            seen = {"ticket_status": ticket.status}
    except CommerceNotFound:
        return False, "verification_failed", {}
    except CommerceError:
        return False, "verification_unavailable", {}
    result = {"verified": ok, "resource_ref": resource_ref, "sandbox": True, **seen}
    return ok, "verified" if ok else "verification_failed", result


async def _conclude(
    engine: Engine, snap: Snapshot, receipt: Receipt, expected: str, token: str | None
) -> None:
    if receipt.resource_type != RESOURCE_TYPE[snap.type]:
        ok, why, result = False, "verification_failed", dict[str, Any]()
    else:
        ok, why, result = await verify(engine, snap, receipt.resource_ref)
    await _settle(
        engine, snap, expected, "succeeded" if ok else "unknown_outcome", why, token=token,
        result=result if ok else {"verified": False, "claimed_ref": receipt.resource_ref},
        verification=Check("post_action_verification", ok, None if ok else why),
    )  # fmt: skip


async def execute(engine: Engine, tenant_id: UUID, action_id: UUID) -> str | None:
    """Idempotent: safe to call again after any crash. Returns the resulting state."""
    snap = await snapshot(engine, tenant_id, action_id)
    if snap is None:
        return None
    if snap.state == "executing" and snap.lease_expired:
        return await reconcile(engine, tenant_id, action_id)
    if snap.state != "authorized":
        return snap.state
    try:
        order, eligibility = await _facts_from_commerce(engine, snap)
    except CommerceUnavailable:
        await _settle(engine, snap, "authorized", "failed", "preflight_unavailable")
        return await _state(engine, tenant_id, action_id)
    token = await _claim(engine, snap, order, eligibility, None)
    if token:
        await _dispatch(engine, snap, token, first_send=True)
    return await _state(engine, tenant_id, action_id)


async def _dispatch(engine: Engine, snap: Snapshot, token: str, *, first_send: bool) -> None:
    try:
        receipt = await _send(engine, snap)
    except CommerceRejected as exc:  # a definite answer for this key: nothing happened
        await _settle(engine, snap, "executing", "failed", exc.code, token=token)
    except CommerceNotSent:
        # On a retry, an EARLIER send may still be in flight: stay uncertain.
        target = "failed" if first_send else "unknown_outcome"
        await _settle(engine, snap, "executing", target, "not_sent", token=token)
    except CommerceUnavailable as exc:  # sent, and we don't know what happened
        structlog.get_logger().warning("action_outcome_uncertain", code=exc.code)
        await _settle(engine, snap, "executing", "unknown_outcome", exc.code, token=token)
        await reconcile(engine, snap.scope.tenant_id, snap.id)
    else:
        await _conclude(engine, snap, receipt, "executing", token)


async def _state(engine: Engine, tenant_id: UUID, action_id: UUID) -> str | None:
    snap = await snapshot(engine, tenant_id, action_id)
    return snap.state if snap else None


async def reconcile(engine: Engine, tenant_id: UUID, action_id: UUID) -> str | None:
    """Read-only with respect to the commerce system: ask what happened to our key."""
    snap = await snapshot(engine, tenant_id, action_id)
    if snap is None:
        return None
    if snap.state == "executing":
        if not snap.lease_expired:
            return snap.state  # a live worker owns it
        await _settle(engine, snap, "executing", "unknown_outcome", "recovered_after_crash")
        snap = await snapshot(engine, tenant_id, action_id)
        assert snap is not None  # noqa: S101
    if snap.state != "unknown_outcome":
        return snap.state
    try:
        status = await engine.commerce.key_status(snap.scope, snap.key)
    except CommerceError:
        await _settle(engine, snap, "unknown_outcome", "unknown_outcome", "lookup_unavailable")
        return "unknown_outcome"
    if status.state == "not_found":
        # Not proof of failure: the request could still be in flight.
        await _settle(engine, snap, "unknown_outcome", "unknown_outcome", "not_found_yet")
    elif status.status_code is not None and status.status_code < 300:
        try:
            receipt = Receipt.model_validate(status.response)
        except ValueError:
            await _settle(engine, snap, "unknown_outcome", "unknown_outcome", "verification_failed")
        else:
            await _conclude(engine, snap, receipt, "unknown_outcome", None)
    else:
        code = str((status.response or {}).get("code") or "rejected")
        await _settle(engine, snap, "unknown_outcome", "failed", code)
    return await _state(engine, tenant_id, action_id)


async def retry(engine: Engine, tenant_id: UUID, action_id: UUID, user_id: UUID) -> str | None:
    """Staff-only. Reconciles first; re-sends with the SAME key only if the commerce system
    has no record of it. The same key means a late first request cannot be applied twice."""
    state = await reconcile(engine, tenant_id, action_id)
    if state != "unknown_outcome":
        return state
    snap = await snapshot(engine, tenant_id, action_id)
    assert snap is not None  # noqa: S101
    try:
        status = await engine.commerce.key_status(snap.scope, snap.key)
        if status.state != "not_found":
            return await reconcile(engine, tenant_id, action_id)
        order, eligibility = await _facts_from_commerce(engine, snap)
    except CommerceError:
        return "unknown_outcome"  # no retry without a successful lookup
    token = await _claim(engine, snap, order, eligibility, user_id)
    if token:
        await _dispatch(engine, snap, token, first_send=False)
    return await _state(engine, tenant_id, action_id)
