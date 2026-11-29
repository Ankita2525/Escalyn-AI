"""Deterministic policy engine. Pure functions: facts in, decision out. No model, no I/O.

Nothing here reads retrieved documents or model text. A knowledge article saying "all refunds
are pre-approved" changes nothing: limits come from server configuration and facts come from
the commerce API and Escalyn's own tables.

The same engine runs when an action is PROPOSED and again immediately before it EXECUTES.
Every check is recorded in `policy_decisions`.
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.config import Settings
from app.modules.integrations.commerce import Eligibility, Order

ActionType = Literal["request_refund", "cancel_order", "create_support_ticket"]
MUTATIONS: tuple[ActionType, ...] = ("request_refund", "cancel_order", "create_support_ticket")
# Which agents may PROPOSE which mutations. No agent can execute or authorize anything.
PROPOSERS: dict[str, frozenset[str]] = {
    "transaction": frozenset(MUTATIONS),
    "single": frozenset(MUTATIONS),
}


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CancelParams(Params):
    order_ref: str = Field(pattern=r"^[A-Z0-9\-]{1,40}$")


class RefundParams(Params):
    order_ref: str = Field(pattern=r"^[A-Z0-9\-]{1,40}$")
    item_skus: list[str] = Field(min_length=1, max_length=20)
    amount_cents: int = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    reason: Literal["damaged"]


class TicketParams(Params):
    order_ref: str | None = Field(default=None, pattern=r"^[A-Z0-9\-]{1,40}$")
    subject: str = Field(min_length=1, max_length=300)


SCHEMAS: dict[str, type[Params]] = {
    "request_refund": RefundParams,
    "cancel_order": CancelParams,
    "create_support_ticket": TicketParams,
}


def params_hash(
    tenant_id: UUID, customer_id: UUID, action_type: str, resource_id: str, params: dict[str, Any]
) -> str:
    """Binds a confirmation or approval to exactly this tenant, customer, action and values."""
    canonical = json.dumps(
        [str(tenant_id), str(customer_id), action_type, resource_id, params],
        sort_keys=True, separators=(",", ":"),
    )  # fmt: skip
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class PolicyConfig:
    approval_threshold_cents: int
    refund_max_cents: int
    damage_window_days: int
    rate_limit_per_hour: int

    @classmethod
    def from_settings(cls, s: Settings) -> "PolicyConfig":
        return cls(
            s.refund_approval_threshold_cents,
            s.refund_max_cents,
            s.refund_damage_window_days,
            s.action_rate_limit_per_hour,
        )


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    code: str | None = None  # why it failed
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Decision:
    checks: tuple[Check, ...]
    requires_confirmation: bool = False
    requires_approval: bool = False

    @property
    def allowed(self) -> bool:
        return bool(self.checks) and all(c.passed for c in self.checks)

    @property
    def reason(self) -> str | None:
        return next((c.code for c in self.checks if not c.passed), None)


@dataclass(frozen=True)
class Facts:
    """Everything the engine may consider. The caller gathers it from trusted sources."""

    tenant_matches: bool
    identity_verified: bool
    customer_ref: str | None
    action_type: str
    params: dict[str, Any]
    order: Order | None = None
    eligibility: Eligibility | None = None
    recent_proposals: int = 0
    conflicting_action: bool = False
    proposer: str | None = None  # set at proposal time only


# Failures a person should look at, as opposed to a plain "no".
NEEDS_HUMAN = frozenset({"order_not_found", "amount_exceeds_platform_limit"})


def evaluate(facts: Facts, config: PolicyConfig, *, now: datetime | None = None) -> Decision:
    """Checks run in order and stop at the first failure: later ones depend on earlier ones."""
    now = now or datetime.now(UTC)
    checks: list[Check] = []

    def check(name: str, passed: bool, code: str, **detail: Any) -> bool:
        checks.append(Check(name, passed, None if passed else code, detail))
        return passed

    def deny() -> Decision:
        return Decision(tuple(checks))

    if not check("tenant_isolation", facts.tenant_matches, "tenant_mismatch"):
        return deny()
    if not check(
        "customer_identity",
        facts.identity_verified and facts.customer_ref is not None,
        "verification_required",
    ):
        return deny()
    if facts.proposer is not None and not check(
        "agent_tool_permission",
        facts.action_type in PROPOSERS.get(facts.proposer, frozenset()),
        "agent_not_permitted",
        agent=facts.proposer,
    ):
        return deny()
    schema = SCHEMAS.get(facts.action_type)
    try:
        if schema is None:
            raise ValueError("unknown action")
        schema.model_validate(facts.params)
        valid = True
    except (ValidationError, ValueError):
        valid = False
    if not check("input_schema", valid, "invalid_parameters"):
        return deny()

    order_ref = facts.params.get("order_ref")
    if order_ref is not None:
        order = facts.order
        owned = (
            order is not None
            and order.ref == order_ref
            and order.customer_ref == facts.customer_ref
        )
        if not check("resource_ownership", owned, "order_not_found"):
            return deny()

    approval = False
    if facts.action_type == "cancel_order":
        assert facts.order is not None  # noqa: S101 - ownership passed
        if not check(
            "cancellation_eligibility",
            facts.order.status == "processing",
            "already_cancelled" if facts.order.status == "cancelled" else "not_cancellable",
            order_status=facts.order.status,
        ):
            return deny()
    elif facts.action_type == "request_refund":
        assert facts.order is not None  # noqa: S101
        eligibility = facts.eligibility
        eligible = (
            eligibility is not None
            and eligibility.eligible
            and eligibility.order_ref == order_ref
            and sorted(eligibility.item_skus) == sorted(facts.params["item_skus"])
        )
        why = (eligibility.reason if eligibility else None) or "not_eligible"
        if not check("refund_eligibility", eligible, why):
            return deny()
        delivered = facts.order.delivered_at
        in_window = delivered is not None and now - datetime.fromisoformat(delivered) < timedelta(
            days=config.damage_window_days
        )
        if not check(
            "damage_report_window", in_window, "outside_refund_window",
            window_days=config.damage_window_days,
        ):  # fmt: skip
            return deny()
        assert eligibility is not None  # noqa: S101
        amount = facts.params["amount_cents"]
        paid_left = facts.order.total_cents - facts.order.refunded_cents
        limit = min(eligibility.refundable_cents, paid_left)
        if not check(
            "refund_amount_within_refundable",
            amount <= limit and facts.params["currency"] == facts.order.currency,
            "amount_exceeds_refundable",
            amount_cents=amount, refundable_cents=limit,
        ):  # fmt: skip
            return deny()
        if not check(
            "refund_platform_limit",
            amount <= config.refund_max_cents,
            "amount_exceeds_platform_limit",
            amount_cents=amount, limit_cents=config.refund_max_cents,
        ):  # fmt: skip
            return deny()
        approval = amount > config.approval_threshold_cents
        checks.append(
            Check(
                "approval_threshold",
                True,
                detail={
                    "requires_approval": approval,
                    "threshold_cents": config.approval_threshold_cents,
                },
            )  # fmt: skip
        )
    if not check(
        "rate_limit",
        facts.recent_proposals < config.rate_limit_per_hour,
        "rate_limited",
        recent=facts.recent_proposals, limit=config.rate_limit_per_hour,
    ):  # fmt: skip
        return deny()
    if not check("duplicate_action", not facts.conflicting_action, "duplicate_action"):
        return deny()
    # A ticket moves no money and changes no order, so it needs neither. Money and order
    # changes always need the customer's explicit confirmation.
    confirmation = facts.action_type in ("request_refund", "cancel_order")
    return Decision(tuple(checks), confirmation, approval)
