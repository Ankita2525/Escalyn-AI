"""Handlers for the Transaction Agent's tools.

Read tools return verified commerce data as code-written text. Mutating tools only PROPOSE:
they create an action that the policy engine allowed and that waits for confirmation and
approval. Nothing here sends a mutation.

Identity comes from the session that sent the message, read from the database. Arguments can
name an order, never a customer or a tenant. Account data goes into the reply but never into
a model prompt.
"""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from app.db import set_context
from app.modules.actions import replies
from app.modules.actions.policy import NEEDS_HUMAN, Check, Decision
from app.modules.actions.service import Origin, propose
from app.modules.actions.store import VerifiedIdentity, record_decision, verified_identity
from app.modules.agents.deps import TurnDeps
from app.modules.integrations.commerce import (
    CommerceNotFound,
    CommerceUnavailable,
    CustomerScope,
    Eligibility,
    Order,
)

VERIFY_TEXT = (
    "Please verify your identity first, using the verification box in this chat. Until then I "
    "can't look up or change anything on an account. Nothing has been looked up or changed."
)
UNAVAILABLE_TEXT = (
    "[SANDBOX] I couldn't get an answer from the order system, so I have no verified "
    "information to give you. Nothing was changed."
)
NOT_DAMAGE_TEXT = (
    "[SANDBOX] I can only handle refunds for damaged or defective items automatically, so a "
    "person needs to review this one. Nothing was changed."
)
_DAMAGE = re.compile(
    r"\b(damaged|broken|broke|defective|cracked|shattered|faulty|dented|torn|"
    r"not working|doesn'?t work|stopped working)\b",
    re.I,
)
_NOT_DAMAGE = re.compile(r"\b(not|isn'?t|wasn'?t|no)\s+(damaged|broken|defective|damage)\b", re.I)
_AMOUNT = re.compile(
    r"\$\s?(\d{1,7}(?:,\d{3})*(?:\.\d{1,2})?)|"
    r"\b(\d{1,7}(?:\.\d{1,2})?)\s*(?:dollars|usd)\b",
    re.I,
)
_WHOLE = re.compile(r"\b(whole|entire|full) order\b|\beverything\b|\ball (the )?items\b", re.I)
_GENERIC = frozenset({"set", "the"})


def mentions_damage(text: str) -> bool:
    return bool(_DAMAGE.search(text)) and not _NOT_DAMAGE.search(text)


def requested_cents(text: str) -> int | None:
    """An amount the customer typed. It can only LOWER a refund; policy rejects more than
    what is refundable. The model never supplies amounts."""
    match = _AMOUNT.search(text)
    if not match:
        return None
    return round(float((match.group(1) or match.group(2)).replace(",", "")) * 100)


def select_items(order: Order, text: str) -> list[str] | None:
    """SKUs the customer meant, or None when we must ask."""
    words = set(re.findall(r"[a-z]+", text.lower()))
    words |= {w[:-1] for w in words if w.endswith("s")}
    scores = {
        i.sku: len(set(i.name.lower().split()) - _GENERIC & words) for i in order.items
    }  # fmt: skip
    best = max(scores.values(), default=0)
    if best:
        return sorted(sku for sku, score in scores.items() if score == best)
    if len(order.items) == 1 or _WHOLE.search(text):
        return sorted(i.sku for i in order.items)
    return None


def _result(status: str, reply: str, **extra: Any) -> dict[str, Any]:
    return {"status": status, "reply": reply, **extra}


async def _identity(deps: TurnDeps) -> VerifiedIdentity | None:
    async with deps.sessions() as db, db.begin():
        await set_context(db, tenant_id=deps.tenant_id)
        return await verified_identity(db, deps.tenant_id, deps.session_id)


async def _deny(deps: TurnDeps, operation: str, check: str, code: str) -> None:
    """Persist a rejection that happens before there is anything to propose."""
    async with deps.sessions() as db, db.begin():
        await set_context(db, tenant_id=deps.tenant_id)
        record_decision(
            db, Decision((Check(check, False, code),)), tenant_id=deps.tenant_id,
            conversation_id=deps.conversation_id, run_id=deps.run_id, action_id=None,
            stage="propose", operation=operation,
        )  # fmt: skip
    await deps.tracer.record("policy", "policy-engine", check, "denied", code=code)


async def _unverified(deps: TurnDeps, operation: str) -> dict[str, Any]:
    await _deny(deps, operation, "customer_identity", "verification_required")
    return _result("verification_required", VERIFY_TEXT)


async def _not_accessible(deps: TurnDeps, operation: str, ref: str) -> dict[str, Any]:
    """Same answer for "does not exist" and "belongs to someone else"."""
    await _deny(deps, operation, "resource_ownership", "order_not_found")
    return _result(
        "denied",
        f"[SANDBOX] I couldn't find order {ref} on your account. Nothing was changed.",
        escalate="order_not_accessible",
    )


async def _which_order(deps: TurnDeps, scope: CustomerScope) -> dict[str, Any]:
    orders = await deps.commerce.list_orders(scope)
    return _result("needs_order_ref", replies.list_text(orders), sensitive=True)


async def _read(deps: TurnDeps, operation: str, order_ref: str | None) -> dict[str, Any]:
    identity = await _identity(deps)
    if identity is None:
        return await _unverified(deps, operation)
    scope = CustomerScope(tenant_id=deps.tenant_id, customer_ref=identity.customer_ref)
    try:
        if operation == "lookup_customer":
            customer = await deps.commerce.get_customer(scope)
            return _result("ok", replies.customer_text(customer), sensitive=True)
        if order_ref is None:
            return await _which_order(deps, scope)
        ref = order_ref.upper()
        try:
            if operation == "get_order":
                text = replies.order_text(await deps.commerce.get_order(scope, ref))
            elif operation == "track_order":
                text = replies.tracking_text(await deps.commerce.track_order(scope, ref))
            else:
                eligibility = await deps.commerce.refund_eligibility(scope, ref, [])
                text = replies.eligibility_text(_apply_window(deps, eligibility))
        except CommerceNotFound:
            return await _not_accessible(deps, operation, ref)
        return _result("ok", text, sensitive=True)
    except CommerceUnavailable:
        return _result("unavailable", UNAVAILABLE_TEXT, escalate="integration_unavailable")


def _apply_window(deps: TurnDeps, e: Eligibility) -> Eligibility:
    """Escalyn's damage window can be stricter than the commerce system's."""
    window = timedelta(days=deps.settings.refund_damage_window_days)
    if e.eligible and e.delivered_at:
        if datetime.now(UTC) - datetime.fromisoformat(e.delivered_at) >= window:
            return e.model_copy(
                update={"eligible": False, "reason": "outside_refund_window",
                        "refundable_cents": 0}
            )  # fmt: skip
    return e


async def _submit(
    deps: TurnDeps,
    agent: str,
    action_type: str,
    resource_id: str,
    params: dict[str, Any],
    *,
    order: Order | None = None,
    eligibility: Eligibility | None = None,
) -> dict[str, Any]:
    assert deps.session_id is not None  # noqa: S101 - identity was resolved from it
    origin = Origin(
        deps.tenant_id, deps.conversation_id, deps.run_id, deps.turn_id, deps.session_id, agent
    )
    proposal = await propose(
        deps.sessions, deps.settings, origin, action_type, resource_id, params,
        order=order, eligibility=eligibility,
    )  # fmt: skip
    await deps.tracer.record(
        "policy", "policy-engine", action_type, proposal.status,
        reason=proposal.reason, action_id=str(proposal.action_id) if proposal.action_id else None,
        state=proposal.state,
    )  # fmt: skip
    if proposal.status == "denied":
        reason = proposal.reason or "invalid_parameters"
        extra: dict[str, Any] = {"reason": reason}
        if reason in NEEDS_HUMAN:
            extra["escalate"] = (
                "order_not_accessible" if reason == "order_not_found" else "above_platform_limit"
            )
        what = (
            replies.describe(action_type, params)
            if reason != "order_not_found"
            else f"do that for order {params.get('order_ref')}"
        )
        text = f"[SANDBOX] I did not {what}: {replies.reason_text(reason)}. Nothing was changed."
        return _result("denied", text, sensitive=True, **extra)
    assert proposal.state is not None and proposal.params is not None  # noqa: S101
    return _result(
        "proposed" if proposal.status == "created" else "existing",
        replies.proposal_text(action_type, proposal.params, proposal.state),
        action_id=str(proposal.action_id), sensitive=True,
    )  # fmt: skip


async def lookup_customer(deps: TurnDeps, args: Any) -> dict[str, Any]:
    return await _read(deps, "lookup_customer", None)


async def get_order(deps: TurnDeps, args: Any) -> dict[str, Any]:
    return await _read(deps, "get_order", args.order_ref)


async def track_order(deps: TurnDeps, args: Any) -> dict[str, Any]:
    return await _read(deps, "track_order", args.order_ref)


async def check_refund_eligibility(deps: TurnDeps, args: Any) -> dict[str, Any]:
    return await _read(deps, "check_refund_eligibility", args.order_ref)


async def cancel_order(deps: TurnDeps, args: Any) -> dict[str, Any]:
    identity = await _identity(deps)
    if identity is None:
        return await _unverified(deps, "cancel_order")
    scope = CustomerScope(tenant_id=deps.tenant_id, customer_ref=identity.customer_ref)
    try:
        if args.order_ref is None:
            return await _which_order(deps, scope)
        ref = args.order_ref.upper()
        try:
            order = await deps.commerce.get_order(scope, ref)
        except CommerceNotFound:
            order = None  # the engine records the ownership rejection
    except CommerceUnavailable:
        return _result("unavailable", UNAVAILABLE_TEXT, escalate="integration_unavailable")
    return await _submit(deps, args.agent, "cancel_order", ref, {"order_ref": ref}, order=order)


async def request_refund(deps: TurnDeps, args: Any) -> dict[str, Any]:
    identity = await _identity(deps)
    if identity is None:
        return await _unverified(deps, "request_refund")
    scope = CustomerScope(tenant_id=deps.tenant_id, customer_ref=identity.customer_ref)
    eligibility: Eligibility | None = None
    try:
        if args.order_ref is None:
            return await _which_order(deps, scope)
        ref = args.order_ref.upper()
        try:
            order = await deps.commerce.get_order(scope, ref)
        except CommerceNotFound:
            return await _not_accessible(deps, "request_refund", ref)
        if not mentions_damage(args.customer_text):
            await _deny(deps, "request_refund", "supported_refund_reason", "needs_human_review")
            return _result("requires_human", NOT_DAMAGE_TEXT, escalate="refund_needs_human_review")
        selected = select_items(order, args.customer_text)
        if selected is None:
            items = ", ".join(i.name for i in order.items)
            return _result(
                "needs_item",
                f"[SANDBOX] Which item on order {ref} is damaged: {items}? Send one message "
                "with the order number, the item (or “the whole order”) and what is wrong.",
                sensitive=True,
            )
        eligibility = await deps.commerce.refund_eligibility(scope, ref, selected)
    except CommerceUnavailable:
        return _result("unavailable", UNAVAILABLE_TEXT, escalate="integration_unavailable")
    asked = requested_cents(args.customer_text)
    amount = asked if asked is not None else eligibility.refundable_cents
    params = {
        "order_ref": ref,
        "item_skus": eligibility.item_skus or selected,
        # An ineligible order has nothing refundable; the engine reports why.
        "amount_cents": amount or order.total_cents,
        "currency": order.currency,
        "reason": "damaged",
    }
    return await _submit(
        deps, args.agent, "request_refund", ref, params, order=order, eligibility=eligibility
    )


async def create_support_ticket(deps: TurnDeps, args: Any) -> dict[str, Any]:
    identity = await _identity(deps)
    if identity is None:
        return await _unverified(deps, "create_support_ticket")
    scope = CustomerScope(tenant_id=deps.tenant_id, customer_ref=identity.customer_ref)
    ref = args.order_ref.upper() if args.order_ref else None
    order = None
    if ref:
        try:
            order = await deps.commerce.get_order(scope, ref)
        except CommerceNotFound:
            order = None
        except CommerceUnavailable:
            return _result("unavailable", UNAVAILABLE_TEXT, escalate="integration_unavailable")
    subject = " ".join(args.customer_text.split())[:300] or "Customer request"
    return await _submit(
        deps, args.agent, "create_support_ticket",
        ref or f"general:{identity.customer_id}", {"order_ref": ref, "subject": subject},
        order=order,
    )  # fmt: skip
