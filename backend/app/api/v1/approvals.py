"""The approvals queue with the context a manager needs to decide. Read-only: decisions go
through /actions/{id}/approve and /reject, which enforce every rule."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.v1.actions import ActionOut, present
from app.api.v1.schemas import Out
from app.auth.deps import DB, Config, CurrentPrincipal
from app.models import Action, ActionTransition, Customer, PolicyDecision, User
from app.modules.actions.replies import money

router = APIRouter(prefix="/approvals", tags=["approvals"])


class Check(Out):
    stage: str
    check_name: str
    passed: bool
    detail: dict[str, Any]


class ApprovalItem(Out):
    action: ActionOut
    customer_name: str | None
    customer_email: str | None
    order_ref: str | None
    amount_cents: int | None
    currency: str | None
    requirement: str
    approver_name: str | None
    rejected_by_name: str | None
    decision_note: str | None
    decided_at: datetime | None
    checks: list[Check]
    photo_evidence: str | None


class ApprovalCount(Out):
    pending: int


PHOTO_NOTE = "Not collected or checked (SANDBOX simplification)"


@router.get("/count")
async def count(db: DB, principal: CurrentPrincipal) -> ApprovalCount:
    pending = await db.scalar(
        select(func.count())
        .select_from(Action)
        .where(Action.tenant_id == principal.tenant_id, Action.state == "awaiting_approval")
    )
    return ApprovalCount(pending=int(pending or 0))


@router.get("")
async def queue(
    db: DB,
    principal: CurrentPrincipal,
    settings: Config,
    view: Literal["pending", "history"] = "pending",
) -> list[ApprovalItem]:
    condition = (
        Action.state == "awaiting_approval"
        if view == "pending"
        else Action.state.notin_(("awaiting_approval", "awaiting_confirmation", "proposed"))
    )
    rows = (
        await db.execute(
            select(Action, Customer)
            .join(Customer, Customer.id == Action.customer_id)
            .where(
                Action.tenant_id == principal.tenant_id,
                Action.requires_approval.is_(True),
                condition,
            )
            # Oldest pending first (it expires first); newest history first.
            .order_by(Action.created_at.asc() if view == "pending" else Action.updated_at.desc())
            .limit(50)
        )
    ).all()
    ids = [action.id for action, _ in rows]
    transitions = (
        await db.scalars(
            select(ActionTransition)
            .where(ActionTransition.action_id.in_(ids), ActionTransition.actor_type == "user")
            .order_by(ActionTransition.id)
        )
    ).all()
    checks = (
        await db.scalars(
            select(PolicyDecision)
            .where(PolicyDecision.action_id.in_(ids))
            .order_by(PolicyDecision.id)
        )
    ).all()
    items = []
    for action, customer in rows:
        rejected_by = note = None
        decided_at = action.approved_at
        for transition in transitions:
            reason = transition.reason or ""
            if transition.action_id == action.id and reason.startswith("approval_rejected"):
                rejecter = await db.get(User, UUID(transition.actor_id))
                rejected_by = rejecter.name if rejecter else None
                decided_at = transition.created_at
                note = reason.partition(": ")[2] or None
        approver = await db.get(User, action.approved_by) if action.approved_by else None
        # Latest result of each check: the one made last is the one that counts.
        latest: dict[str, PolicyDecision] = {
            c.check_name: c for c in checks if c.action_id == action.id
        }
        amount = action.params.get("amount_cents")
        requirement = (
            f"Refund of {money(amount, action.params.get('currency', 'USD'))} is above the "
            f"{money(settings.refund_approval_threshold_cents)} approval threshold."
            if amount is not None
            else "Policy requires a manager or admin."
        )
        items.append(
            ApprovalItem(
                action=present(action),
                customer_name=customer.name,
                customer_email=None if principal.mcp else customer.email,  # not for MCP
                order_ref=action.params.get("order_ref"),
                amount_cents=amount,
                currency=action.params.get("currency"),
                requirement=requirement,
                approver_name=approver.name if approver else None,
                rejected_by_name=rejected_by,
                decision_note=note,
                decided_at=decided_at,
                checks=[Check.model_validate(c) for c in latest.values()],
                photo_evidence=PHOTO_NOTE if action.params.get("reason") == "damaged" else None,
            )
        )
    return items
