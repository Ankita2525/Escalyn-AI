"""Business-action routes: customer verification and confirmation, staff approval and
recovery, and (outside production) the sandbox mailbox and failure injection.

None of these use the request-wide `DB` dependency where a commerce call or a model call can
follow: authentication runs in its own short transaction.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import Field, StringConstraints
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas import Email, Out, Strict
from app.auth.deps import (
    DB,
    Bearer,
    Config,
    CurrentCustomer,
    CustomerPrincipal,
    Principal,
    get_customer,
    get_identity,
    get_principal,
)
from app.db import set_context
from app.models import Action, ActionTransition, Customer, CustomerSession, PolicyDecision
from app.modules.actions import executor, service
from app.modules.actions.replies import describe, reason_text
from app.modules.actions.store import unpublished_runs, verified_identity
from app.modules.actions.workflow import advance
from app.modules.agents.runtime import Runtime
from app.modules.conversations.service import get_owned_conversation
from app.modules.integrations.commerce import CommerceError
from app.modules.verification import service as verification

public_router = APIRouter(prefix="/public", tags=["public actions"])
router = APIRouter(tags=["actions"])
sandbox_router = APIRouter(prefix="/sandbox", tags=["SANDBOX demo tools"])
TenantHeader = Annotated[UUID | None, Header()]
Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Code = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{6}$")]


class VerifyStartIn(Strict):
    email: Email


class VerifyCodeIn(Strict):
    code: Code


class VerificationOut(Out):
    verified: bool
    name: str | None = None
    email: str | None = None


class Seen(Strict):
    """The caller states which exact parameters they are deciding about."""

    params_hash: Hash


class DecideIn(Seen):
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = None


class ActionOut(Out):
    id: UUID
    conversation_id: UUID
    type: str
    resource_id: str
    state: str
    params: dict[str, Any]
    params_hash: str
    summary: str
    requires_confirmation: bool
    requires_approval: bool
    confirmed_at: datetime | None
    approved_at: datetime | None
    expires_at: datetime
    created_at: datetime
    updated_at: datetime
    result: dict[str, Any] | None
    error_code: str | None
    reason: str | None
    send_count: int
    sandbox: bool = True


class TransitionOut(Out):
    from_state: str | None
    to_state: str
    actor_type: str
    reason: str | None
    created_at: datetime


class DecisionOut(Out):
    action_id: UUID | None
    stage: str
    operation: str
    check_name: str
    passed: bool
    detail: dict[str, Any]
    created_at: datetime


class ActionDetail(ActionOut):
    idempotency_key: str
    transitions: list[TransitionOut]
    decisions: list[DecisionOut]


def present(action: Action) -> ActionOut:
    return ActionOut(
        **{
            name: getattr(action, name)
            for name in ActionOut.model_fields
            if name not in ("summary", "reason", "sandbox")
        },
        summary=describe(action.type, action.params),
        reason=reason_text(action.error_code) if action.error_code else None,
    )


def _runtime(request: Request) -> Runtime:
    runtime: Runtime = request.app.state.runtime
    return runtime


async def _customer(request: Request, settings: Config, credentials: Bearer) -> CustomerPrincipal:
    async with _runtime(request).sessions() as db, db.begin():
        return await get_customer(db, settings, credentials)


async def _staff(
    request: Request,
    settings: Config,
    credentials: Bearer,
    tenant_id: UUID | None,
    *roles: str,
) -> Principal:
    async with _runtime(request).sessions() as db, db.begin():
        identity = await get_identity(request, db, settings, credentials)
        principal = await get_principal(db, identity, tenant_id)
    if roles and principal.role not in roles:
        raise HTTPException(403, "Your role does not allow this action")
    return principal


def _http(exc: service.ActionConflict) -> HTTPException:
    return HTTPException(exc.status, exc.message)


async def _load(request: Request, tenant_id: UUID, action_id: UUID) -> ActionOut:
    async with _runtime(request).sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        action = await db.scalar(
            select(Action).where(Action.tenant_id == tenant_id, Action.id == action_id)
        )
        if action is None:
            raise HTTPException(404, "Action not found")
        return present(action)


# ---- customer ---------------------------------------------------------------------------


@public_router.post("/verify/start", status_code=202)
async def verify_start(
    body: VerifyStartIn, request: Request, settings: Config, credentials: Bearer
) -> dict[str, str]:
    customer = await _customer(request, settings, credentials)
    runtime = _runtime(request)
    try:
        await verification.start(
            runtime.sessions, settings, runtime.commerce, customer.tenant_id,
            customer.session_id, body.email,
        )  # fmt: skip
    except verification.VerificationError as exc:
        raise HTTPException(exc.status, exc.message) from None
    # Identical whether or not the address belongs to a customer.
    return {"message": "If that email belongs to a customer, a one-time code is on its way."}


@public_router.post("/verify/complete")
async def verify_complete(
    body: VerifyCodeIn, request: Request, settings: Config, credentials: Bearer
) -> VerificationOut:
    customer = await _customer(request, settings, credentials)
    try:
        name = await verification.complete(
            _runtime(request).sessions, settings, customer.tenant_id, customer.session_id,
            body.code,
        )  # fmt: skip
    except verification.VerificationError as exc:
        raise HTTPException(exc.status, exc.message) from None
    return VerificationOut(verified=True, name=name)


@public_router.get("/verify/status")
async def verify_status(db: DB, customer: CurrentCustomer) -> VerificationOut:
    identity = await verified_identity(db, customer.tenant_id, customer.session_id)
    if identity is None:
        return VerificationOut(verified=False)
    row = await db.get(Customer, identity.customer_id)
    assert row is not None  # noqa: S101
    return VerificationOut(verified=True, name=row.name, email=row.email)


@public_router.post("/verify/end")
async def verify_end(db: DB, customer: CurrentCustomer) -> VerificationOut:
    session = await db.get(CustomerSession, customer.session_id)
    if session:
        session.verified, session.verified_until = False, None
    return VerificationOut(verified=False)


@public_router.get("/conversations/{conversation_id}/actions")
async def my_actions(conversation_id: UUID, db: DB, customer: CurrentCustomer) -> list[ActionOut]:
    await get_owned_conversation(db, customer, conversation_id)
    identity = await verified_identity(db, customer.tenant_id, customer.session_id)
    if identity is None:  # action details are account data
        return []
    rows = await db.scalars(
        select(Action)
        .where(
            Action.conversation_id == conversation_id,
            Action.session_id == customer.session_id,
            Action.customer_id == identity.customer_id,
            or_(Action.run_id.is_(None), Action.run_id.not_in(unpublished_runs())),
        )
        .order_by(Action.created_at.desc())
        .limit(50)
    )
    return [present(a) for a in rows]


@public_router.post("/actions/{action_id}/confirm")
async def confirm_action(
    action_id: UUID, body: Seen, request: Request, settings: Config, credentials: Bearer
) -> ActionOut:
    customer = await _customer(request, settings, credentials)
    runtime = _runtime(request)
    try:
        await service.confirm(
            runtime.sessions, settings, customer.tenant_id, customer.session_id, action_id,
            body.params_hash,
        )  # fmt: skip
    except service.ActionConflict as exc:
        raise _http(exc) from None
    await advance(runtime.engine, customer.tenant_id, action_id)
    return await _load(request, customer.tenant_id, action_id)


@public_router.post("/actions/{action_id}/cancel")
async def cancel_action(
    action_id: UUID, request: Request, settings: Config, credentials: Bearer
) -> ActionOut:
    customer = await _customer(request, settings, credentials)
    runtime = _runtime(request)
    try:
        await service.customer_cancel(
            runtime.sessions, customer.tenant_id, customer.session_id, action_id
        )
    except service.ActionConflict as exc:
        raise _http(exc) from None
    await advance(runtime.engine, customer.tenant_id, action_id)
    return await _load(request, customer.tenant_id, action_id)


# ---- staff ------------------------------------------------------------------------------


async def _staff_actions(
    db: AsyncSession, tenant_id: UUID, state: str | None, conversation_id: UUID | None
) -> list[ActionOut]:
    query = select(Action).where(Action.tenant_id == tenant_id)
    if state:
        query = query.where(Action.state == state)
    if conversation_id:
        query = query.where(Action.conversation_id == conversation_id)
    rows = await db.scalars(query.order_by(Action.created_at.desc()).limit(100))
    return [present(a) for a in rows]


@router.get("/actions")
async def list_actions(
    request: Request,
    settings: Config,
    credentials: Bearer,
    state: str | None = None,
    conversation_id: UUID | None = None,
    x_tenant_id: TenantHeader = None,
) -> list[ActionOut]:
    principal = await _staff(request, settings, credentials, x_tenant_id)
    async with _runtime(request).sessions() as db, db.begin():
        await set_context(db, tenant_id=principal.tenant_id, audience="staff")
        return await _staff_actions(db, principal.tenant_id, state, conversation_id)


@router.get("/actions/{action_id}")
async def action_detail(
    action_id: UUID,
    request: Request,
    settings: Config,
    credentials: Bearer,
    x_tenant_id: TenantHeader = None,
) -> ActionDetail:
    principal = await _staff(request, settings, credentials, x_tenant_id)
    async with _runtime(request).sessions() as db, db.begin():
        await set_context(db, tenant_id=principal.tenant_id, audience="staff")
        action = await db.scalar(
            select(Action).where(Action.tenant_id == principal.tenant_id, Action.id == action_id)
        )
        if action is None:
            raise HTTPException(404, "Action not found")
        transitions = await db.scalars(
            select(ActionTransition)
            .where(ActionTransition.action_id == action_id)
            .order_by(ActionTransition.id)
        )
        decisions = await db.scalars(
            select(PolicyDecision)
            .where(PolicyDecision.action_id == action_id)
            .order_by(PolicyDecision.id)
        )
        return ActionDetail(
            **present(action).model_dump(),
            idempotency_key=action.idempotency_key,
            transitions=[TransitionOut.model_validate(t) for t in transitions],
            decisions=[DecisionOut.model_validate(d) for d in decisions],
        )


@router.get("/policy-decisions")
async def policy_decisions(
    request: Request,
    settings: Config,
    credentials: Bearer,
    conversation_id: UUID,
    x_tenant_id: TenantHeader = None,
) -> list[DecisionOut]:
    """Includes rejected proposals, which never became actions."""
    principal = await _staff(request, settings, credentials, x_tenant_id)
    async with _runtime(request).sessions() as db, db.begin():
        await set_context(db, tenant_id=principal.tenant_id, audience="staff")
        rows = await db.scalars(
            select(PolicyDecision)
            .where(
                PolicyDecision.tenant_id == principal.tenant_id,
                PolicyDecision.conversation_id == conversation_id,
            )
            .order_by(PolicyDecision.id.desc())
            .limit(200)
        )
        return [DecisionOut.model_validate(d) for d in rows]


async def _decide(
    approve: bool,
    action_id: UUID,
    body: DecideIn,
    request: Request,
    settings: Config,
    credentials: Bearer,
    tenant_id: UUID | None,
) -> ActionOut:
    principal = await _staff(request, settings, credentials, tenant_id)
    runtime = _runtime(request)
    try:  # the role is checked again inside the deciding transaction
        await service.decide_approval(
            runtime.sessions, principal.tenant_id, principal.user_id, action_id,
            approve=approve, seen_hash=body.params_hash, note=body.note,
        )  # fmt: skip
    except service.ActionConflict as exc:
        raise _http(exc) from None
    await advance(runtime.engine, principal.tenant_id, action_id)
    return await _load(request, principal.tenant_id, action_id)


@router.post("/actions/{action_id}/approve")
async def approve(
    action_id: UUID,
    body: DecideIn,
    request: Request,
    settings: Config,
    credentials: Bearer,
    x_tenant_id: TenantHeader = None,
) -> ActionOut:
    return await _decide(True, action_id, body, request, settings, credentials, x_tenant_id)


@router.post("/actions/{action_id}/reject")
async def reject(
    action_id: UUID,
    body: DecideIn,
    request: Request,
    settings: Config,
    credentials: Bearer,
    x_tenant_id: TenantHeader = None,
) -> ActionOut:
    return await _decide(False, action_id, body, request, settings, credentials, x_tenant_id)


Recovery = Literal["reconcile", "retry", "resume"]


@router.post("/actions/{action_id}/{operation}")
async def recover(
    action_id: UUID,
    operation: Recovery,
    request: Request,
    settings: Config,
    credentials: Bearer,
    x_tenant_id: TenantHeader = None,
) -> ActionOut:
    """reconcile: ask the commerce system what happened (never sends).
    retry: reconcile, then re-send with the SAME key only if there is no record of it.
    resume: continue a workflow interrupted by a crash."""
    principal = await _staff(request, settings, credentials, x_tenant_id, "admin", "manager")
    await _load(request, principal.tenant_id, action_id)  # 404 before doing anything
    engine = _runtime(request).engine
    if operation == "reconcile":
        await executor.reconcile(engine, principal.tenant_id, action_id)
    elif operation == "retry":
        await executor.retry(engine, principal.tenant_id, action_id, principal.user_id)
    await advance(engine, principal.tenant_id, action_id)
    return await _load(request, principal.tenant_id, action_id)


# ---- SANDBOX demo tools (not mounted in production) --------------------------------------


class SandboxFaultIn(Strict):
    operation: Literal["read", "cancel", "refund", "ticket", "lookup"]
    mode: Literal["http_500", "unavailable", "timeout", "delay", "commit_then_timeout"]
    delay_ms: int = Field(default=5000, ge=0, le=30_000)
    remaining: int | None = Field(default=1, ge=1, le=100)


async def _sandbox(coroutine: Any) -> Any:
    try:
        return await coroutine
    except CommerceError as exc:
        raise HTTPException(503, f"SANDBOX service unavailable ({exc.code})") from None


@sandbox_router.get("/outbox")
async def outbox(
    request: Request, settings: Config, credentials: Bearer, x_tenant_id: TenantHeader = None
) -> Any:
    """Stands in for the customer's email inbox."""
    principal = await _staff(request, settings, credentials, x_tenant_id, "admin", "manager")
    return await _sandbox(_runtime(request).commerce.read_outbox(principal.tenant_id))


@sandbox_router.get("/faults")
async def get_faults(
    request: Request, settings: Config, credentials: Bearer, x_tenant_id: TenantHeader = None
) -> Any:
    principal = await _staff(request, settings, credentials, x_tenant_id, "admin")
    return await _sandbox(_runtime(request).commerce.faults(principal.tenant_id))


@sandbox_router.put("/faults")
async def put_fault(
    body: SandboxFaultIn,
    request: Request,
    settings: Config,
    credentials: Bearer,
    x_tenant_id: TenantHeader = None,
) -> Any:
    principal = await _staff(request, settings, credentials, x_tenant_id, "admin")
    commerce = _runtime(request).commerce
    return await _sandbox(commerce.faults(principal.tenant_id, "PUT", body.model_dump()))


@sandbox_router.delete("/faults")
async def delete_faults(
    request: Request, settings: Config, credentials: Bearer, x_tenant_id: TenantHeader = None
) -> Any:
    principal = await _staff(request, settings, credentials, x_tenant_id, "admin")
    return await _sandbox(_runtime(request).commerce.faults(principal.tenant_id, "DELETE"))
