"""Proposing, confirming, approving and withdrawing actions. Nothing here calls the commerce
system and nothing here executes: it only decides what is allowed to be executed later."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import set_context
from app.models import Action, AgentRun, AuditLog, Membership
from app.modules.actions.policy import Decision, Facts, PolicyConfig, evaluate, params_hash
from app.modules.actions.store import (
    OPEN_STATES,
    SYSTEM,
    WAITING_STATES,
    Actor,
    lock_action,
    lock_conversation,
    ownership_intact,
    record_decision,
    transition,
    unpublished_runs,
    utcnow,
    verified_identity,
)
from app.modules.integrations.commerce import Eligibility, Order

APPROVER_ROLES = ("admin", "manager")


class ActionConflict(Exception):
    """The request is not valid for the action's current state. `status` is the HTTP code."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass(frozen=True)
class Proposal:
    status: str  # created | existing | denied
    action_id: UUID | None = None
    state: str | None = None
    params: dict[str, Any] | None = None
    reason: str | None = None


@dataclass(frozen=True)
class Origin:
    """Where a proposal comes from. All values come from server records."""

    tenant_id: UUID
    conversation_id: UUID
    run_id: UUID
    turn_id: UUID
    session_id: UUID
    proposer: str


def action_identity(tenant_id: UUID, turn_id: UUID, action_type: str, resource_id: str) -> UUID:
    """Deterministic: a turn that reruns after a crash derives the same action, and so the
    same idempotency key. A later request is a new turn, so a new action and key."""
    return uuid5(tenant_id, f"{turn_id}:{action_type}:{resource_id}")


def idempotency_key(tenant_id: UUID, action_id: UUID) -> str:
    return f"esc-{uuid5(tenant_id, f'key:{action_id}').hex}"


async def propose(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    origin: Origin,
    action_type: str,
    resource_id: str,
    params: dict[str, Any],
    *,
    order: Order | None = None,
    eligibility: Eligibility | None = None,
) -> Proposal:
    tenant = origin.tenant_id
    action_id = action_identity(tenant, origin.turn_id, action_type, resource_id)
    config = PolicyConfig.from_settings(settings)
    async with sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant)
        conversation = await lock_conversation(db, origin.conversation_id)
        if conversation is None or conversation.owner_type != "ai":
            return Proposal("denied", reason="human_owned")
        rerun = await db.get(Action, action_id)
        if rerun is not None:
            return Proposal("existing", rerun.id, rerun.state, rerun.params)
        identity = await verified_identity(db, tenant, origin.session_id)
        digest = None
        conflicting = False
        recent = 0
        if identity is not None:
            # Serialises proposals per customer, so counting and inserting cannot race.
            await db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": f"actions:{tenant}:{identity.customer_id}"},
            )
            digest = params_hash(tenant, identity.customer_id, action_type, resource_id, params)
            current = await db.scalar(
                select(Action)
                .where(
                    Action.tenant_id == tenant,
                    Action.type == action_type,
                    Action.resource_id == resource_id,
                    Action.state.in_(OPEN_STATES),
                )
                .with_for_update()
            )
            if current is not None and current.state in WAITING_STATES:
                if current.expires_at <= utcnow():
                    await transition(
                        db, current, "rejected", SYSTEM, "expired", error_code="expired"
                    )
                    current = None
            if current is not None:
                mine = (
                    current.customer_id == identity.customer_id
                    and current.conversation_id == origin.conversation_id
                )
                usable = mine and current.session_id == identity.session_id
                same = usable and current.params_hash == digest
                if same and (
                    current.state not in WAITING_STATES or ownership_intact(conversation, current)
                ):
                    return Proposal("existing", current.id, current.state, current.params)
                if mine and current.state in WAITING_STATES:
                    # Changed parameters: the old authorization dies with the old action.
                    await transition(
                        db, current, "rejected", SYSTEM, "superseded", error_code="superseded"
                    )
                else:
                    conflicting = True
            recent = int(
                await db.scalar(
                    select(func.count())
                    .select_from(Action)
                    .where(
                        Action.tenant_id == tenant,
                        Action.customer_id == identity.customer_id,
                        Action.type == action_type,
                        Action.created_at > utcnow() - timedelta(hours=1),
                    )
                )
                or 0
            )
        decision = evaluate(
            Facts(
                tenant_matches=conversation.tenant_id == tenant,
                identity_verified=identity is not None,
                customer_ref=identity.customer_ref if identity else None,
                action_type=action_type,
                params=params,
                order=order,
                eligibility=eligibility,
                recent_proposals=recent,
                conflicting_action=conflicting,
                proposer=origin.proposer,
            ),
            config,
        )
        action = None
        if decision.allowed:
            assert identity is not None and digest is not None  # noqa: S101
            action = Action(
                id=action_id, tenant_id=tenant, conversation_id=origin.conversation_id,
                session_id=identity.session_id, customer_id=identity.customer_id,
                run_id=origin.run_id, turn_id=origin.turn_id, type=action_type,
                resource_id=resource_id, params=params, params_hash=digest,
                idempotency_key=idempotency_key(tenant, action_id), state="proposed",
                requires_confirmation=decision.requires_confirmation,
                requires_approval=decision.requires_approval,
                ownership_epoch=conversation.ownership_epoch,
                expires_at=utcnow() + timedelta(seconds=settings.confirmation_ttl_seconds),
            )  # fmt: skip
            db.add(action)
            await db.flush()
            await db.refresh(action)
        record_decision(
            db, decision, tenant_id=tenant, conversation_id=origin.conversation_id,
            run_id=origin.run_id, action_id=action.id if action else None, stage="propose",
            operation=action_type,
        )  # fmt: skip
        if action is None:
            return Proposal("denied", reason=decision.reason)
        await transition(db, action, _first_state(decision), Actor("agent", origin.proposer))
        return Proposal("created", action.id, action.state, action.params)


def _first_state(decision: Decision) -> str:
    if decision.requires_confirmation:
        return "awaiting_confirmation"
    return "awaiting_approval" if decision.requires_approval else "authorized"


async def _expired(db: AsyncSession, action: Action) -> bool:
    if action.state in WAITING_STATES and action.expires_at <= utcnow():
        await transition(db, action, "rejected", SYSTEM, "expired", error_code="expired")
        return True
    return False


def _require_state(action: Action, expected: tuple[str, ...]) -> ActionConflict | None:
    if action.state in expected:
        return None
    return ActionConflict(409, "wrong_state", f"This action is already {action.state}.")


async def confirm(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    tenant_id: UUID,
    session_id: UUID,
    action_id: UUID,
    seen_hash: str,
) -> str:
    """The customer confirms exactly what they were shown (`seen_hash`). Single use."""
    problem: ActionConflict | None = None
    state = ""
    # Errors are raised after the block, so a rejection recorded inside it still commits.
    async with sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        locked = await lock_action(db, tenant_id, action_id)
        identity = await verified_identity(db, tenant_id, session_id)
        if locked is None or locked[1].session_id != session_id:
            raise ActionConflict(404, "not_found", "Action not found")
        conversation, action = locked
        if identity is None or identity.customer_id != action.customer_id:
            raise ActionConflict(403, "verification_required", "Verify your identity again.")
        if problem := _require_state(action, ("awaiting_confirmation",)):
            pass
        elif await _expired(db, action):
            problem = ActionConflict(409, "expired", "This request expired. Please ask again.")
        elif seen_hash != action.params_hash:
            problem = ActionConflict(
                409, "parameters_changed", "The details changed. Review the action again."
            )
        elif not ownership_intact(conversation, action):
            await transition(
                db, action, "rejected", SYSTEM, "human_takeover", error_code="human_takeover"
            )
            problem = ActionConflict(409, "human_takeover", "A person now handles this chat.")
        elif await db.scalar(unpublished_runs().where(AgentRun.id == action.run_id)):
            problem = ActionConflict(
                409, "not_ready", "The assistant is still preparing this request."
            )
        else:
            target = "awaiting_approval" if action.requires_approval else "authorized"
            values: dict[str, Any] = {
                "confirmed_at": utcnow(), "confirmed_params_hash": action.params_hash,
            }  # fmt: skip
            if action.requires_approval:
                values["expires_at"] = utcnow() + timedelta(seconds=settings.approval_ttl_seconds)
            await transition(
                db, action, target, Actor("customer", str(identity.customer_id)), "confirmed",
                **values,
            )  # fmt: skip
            state = action.state
    if problem:
        raise problem
    return state


async def customer_cancel(
    sessions: async_sessionmaker[AsyncSession], tenant_id: UUID, session_id: UUID, action_id: UUID
) -> None:
    async with sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        locked = await lock_action(db, tenant_id, action_id)
        if locked is None or locked[1].session_id != session_id:
            raise ActionConflict(404, "not_found", "Action not found")
        _, action = locked
        if problem := _require_state(action, WAITING_STATES):
            raise problem
        await transition(
            db, action, "rejected", Actor("customer", str(action.customer_id)),
            "customer_cancelled", error_code="customer_cancelled",
        )  # fmt: skip


async def decide_approval(
    sessions: async_sessionmaker[AsyncSession],
    tenant_id: UUID,
    user_id: UUID,
    action_id: UUID,
    *,
    approve: bool,
    seen_hash: str,
    note: str | None = None,
) -> None:
    problem: ActionConflict | None = None
    async with sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id, audience="staff")
        locked = await lock_action(db, tenant_id, action_id)
        if locked is None:
            raise ActionConflict(404, "not_found", "Action not found")
        conversation, action = locked
        # Read the role again here, in the deciding transaction.
        role = await db.scalar(
            select(Membership.role).where(
                Membership.tenant_id == tenant_id, Membership.user_id == user_id
            )
        )
        if role not in APPROVER_ROLES:
            raise ActionConflict(403, "not_approver", "Only a manager or admin can decide this.")
        if problem := _require_state(action, ("awaiting_approval",)):
            pass
        elif await _expired(db, action):
            problem = ActionConflict(409, "expired", "This request expired.")
        elif seen_hash != action.params_hash:
            problem = ActionConflict(409, "parameters_changed", "The details changed.")
        elif approve and not ownership_intact(conversation, action):
            await transition(
                db, action, "rejected", SYSTEM, "human_takeover", error_code="human_takeover"
            )
            problem = ActionConflict(409, "human_takeover", "A person took over this chat.")
        else:
            actor = Actor("user", str(user_id))
            if approve:
                await transition(
                    db, action, "authorized", actor, "approved", approved_by=user_id,
                    approved_at=utcnow(), approved_params_hash=action.params_hash,
                )  # fmt: skip
            else:
                await transition(
                    db, action, "rejected", actor,
                    # The note is staff-only: customers see the generic reason code.
                    f"approval_rejected: {note}" if note else "approval_rejected",
                    error_code="approval_rejected",
                )  # fmt: skip
            db.add(
                AuditLog(
                    tenant_id=tenant_id,
                    actor_type="user",
                    actor_id=str(user_id),
                    action="action.approved" if approve else "action.rejected",
                    target=str(action.id),
                    detail={"params_hash": action.params_hash},
                )  # fmt: skip
            )
    if problem:
        raise problem


async def history_lines(db: AsyncSession, conversation_id: UUID) -> tuple[list[str], list[str]]:
    """(every action with its state, only the verified successes). Written by code, for
    handoffs: a person taking over sees exactly what was and was not done."""
    rows = await db.scalars(
        select(Action).where(Action.conversation_id == conversation_id).order_by(Action.created_at)
    )
    history, completed = [], []
    for a in rows:
        line = f"{a.type} {a.resource_id}: {a.state}"
        if a.error_code:
            line += f" ({a.error_code})"
        history.append(line[:200])
        if a.state == "succeeded" and (a.result or {}).get("verified"):
            completed.append(f"{a.type} {a.resource_id} ({(a.result or {}).get('resource_ref')})")
    return history[-20:], completed[-20:]
