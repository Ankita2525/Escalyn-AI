"""Customer-facing text about orders and actions. Written by code from VERIFIED commerce API
responses; no model writes or edits these sentences, and no model ever receives the data."""

from typing import Any

from app.modules.integrations.commerce import Customer, Eligibility, Order, OrderSummary, Tracking

TAG = "[SANDBOX]"
HUMAN_OFFER = 'You can reply "talk to a human" to reach our team.'


def money(cents: int, currency: str = "USD") -> str:
    symbol = "$" if currency == "USD" else f"{currency} "
    return f"{symbol}{cents / 100:,.2f}"


def describe(action_type: str, params: dict[str, Any]) -> str:
    if action_type == "cancel_order":
        return f"cancel order {params['order_ref']}"
    if action_type == "request_refund":
        return (
            f"refund {money(params['amount_cents'], params['currency'])} on order "
            f"{params['order_ref']}"
        )
    order = f" about order {params['order_ref']}" if params.get("order_ref") else ""
    return f"open a support ticket{order}"


def order_text(order: Order) -> str:
    items = ", ".join(
        f"{i.name} ({money(i.unit_price_cents, order.currency)}"
        + (", refunded)" if i.refunded else ")")
        for i in order.items
    )
    return (
        f"{TAG} Order {order.ref}: status {order.status}. Items: {items}. "
        f"Total {money(order.total_cents, order.currency)}."
    )


def list_text(orders: list[OrderSummary]) -> str:
    if not orders:
        return f"{TAG} I found no orders on your account."
    listed = "; ".join(f"{o.ref} ({o.status})" for o in orders)
    return f"{TAG} Which order do you mean? Your orders: {listed}."


def tracking_text(t: Tracking) -> str:
    if t.shipment is None:
        return f"{TAG} Order {t.order_ref}: status {t.order_status}. It has no shipment yet."
    s = t.shipment
    return (
        f"{TAG} Order {t.order_ref}: status {t.order_status}. {s.carrier} tracking "
        f"{s.tracking_number}: {s.status.replace('_', ' ')}, {s.last_location} "
        f"(updated {s.updated_at[:16].replace('T', ' ')} UTC)."
    )


def customer_text(customer: Customer) -> str:
    return f"{TAG} Your account: {customer.name}, {customer.email}."


def eligibility_text(e: Eligibility) -> str:
    if e.eligible:
        return (
            f"{TAG} Order {e.order_ref} shows {money(e.refundable_cents, e.currency)} as "
            "refundable if items arrived damaged. Final eligibility is checked when you ask."
        )
    return f"{TAG} Order {e.order_ref} is not refundable: {reason_text(e.reason)}."


_REASONS = {
    "order_not_found": "I couldn't find that order on your account",
    "already_cancelled": "that order is already cancelled",
    "not_cancellable": "only orders that have not shipped can be cancelled",
    "not_delivered": "the order has not been delivered",
    "already_refunded": "those items have already been refunded",
    "item_not_in_order": "that item is not on the order",
    "outside_refund_window": "the window for reporting damage has passed",
    "amount_exceeds_refundable": "the amount is more than what is refundable",
    "amount_exceeds_platform_limit": "the amount is too large to handle automatically",
    "rate_limited": "there have been too many requests of this kind in the last hour",
    "duplicate_action": "another request for this order is still in progress",
    "verification_required": "your identity is not verified (or the verification expired)",
    "approval_rejected": "a manager did not approve it",
    "customer_cancelled": "you cancelled the request",
    "expired": "the request expired",
    "invalid_parameters": "the request details were not valid",
    "preflight_unavailable": "the order system was unavailable, so nothing was sent",
    "not_sent": "the order system could not be reached, so nothing was sent",
}


def reason_text(code: str | None) -> str:
    return _REASONS.get(code or "", "it did not pass the safety checks")


def proposal_text(action_type: str, params: dict[str, Any], state: str) -> str:
    what = describe(action_type, params)
    if state == "awaiting_confirmation":
        return (
            f"{TAG} I can {what}. Please review it and press Confirm or Cancel. "
            "Nothing has changed yet."
        )
    if state == "awaiting_approval":
        return f"{TAG} The request to {what} is waiting for a manager. Nothing has changed yet."
    if state == "authorized":
        return f"{TAG} I will now {what} and report the verified result. Nothing has changed yet."
    return (
        f"{TAG} There is already a request to {what}; its status is "
        f"{state.replace('_', ' ')}. I haven't started another one."
    )


def outcome_text(
    action_type: str, params: dict[str, Any], state: str, result: dict[str, Any], code: str | None
) -> str:
    what = describe(action_type, params)
    if state == "succeeded":
        if not result.get("verified"):  # never claim success without the re-read
            raise ValueError("Unverified results cannot be reported as success")
        ref = result["resource_ref"]
        if action_type == "cancel_order":
            return f"{TAG} Verified: order {ref} is now cancelled."
        if action_type == "request_refund":
            amount = money(params["amount_cents"], params["currency"])
            return (
                f"{TAG} Verified: refund {ref} of {amount} on order "
                f"{params['order_ref']} is recorded."
            )
        return f"{TAG} Verified: support ticket {ref} is open."
    if state == "awaiting_approval":
        return (
            f"{TAG} Thanks for confirming. The request to {what} needs a manager's approval. "
            "Nothing has changed yet."
        )
    if state == "unknown_outcome":
        return (
            f"{TAG} I can't yet confirm whether the request to {what} went through. Please don't "
            "submit it again. I've asked our team to check it."
        )
    if state == "failed":
        return (
            f"{TAG} I couldn't {what}: {reason_text(code)}. I have no confirmation of any "
            "change, and I've asked our team to take a look."
        )
    return f"{TAG} I did not {what}: {reason_text(code)}. Nothing was changed. {HUMAN_OFFER}"
