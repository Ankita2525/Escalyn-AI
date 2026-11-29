"""Staff routes: conversations, human takeover and release, agent runs and execution traces.

The inbox, operator replies, assignment and resolution are in inbox.py. Tenant scope comes
from the staff principal (and RLS)."""

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas import Out
from app.auth.deps import (
    DB,
    Bearer,
    Config,
    CurrentPrincipal,
    Principal,
    get_identity,
    get_principal,
    require_role,
)
from app.models import (
    AgentRun,
    AuditLog,
    Conversation,
    Handoff,
    OperatorSuggestion,
    TraceEvent,
)
from app.modules.actions.store import Actor, reject_unsent
from app.modules.agents.runtime import Runtime, resume
from app.modules.conversations.deletion import DeletionBlocked, delete_conversation

router = APIRouter(tags=["conversations"])


class ConversationState(Out):
    id: UUID
    status: str
    owner_type: str
    owner_user_id: UUID | None
    priority: str
    version: int
    last_message_at: datetime


class RunOut(Out):
    id: UUID
    conversation_id: UUID
    turn_id: UUID
    mode: str
    provider: str
    model: str
    simulated: bool
    status: str
    outcome: str | None
    attempts: int
    hops: int
    llm_calls: int
    tool_calls: int
    tokens_in: int | None
    tokens_out: int | None
    latency_ms: int | None
    error_code: str | None
    created_at: datetime


class EventOut(Out):
    id: int
    kind: str
    agent: str
    name: str
    status: str
    started_at: datetime
    duration_ms: int
    tokens_in: int | None
    tokens_out: int | None
    attrs: dict[str, Any]


class HandoffOut(Out):
    summary: dict[str, Any]
    priority: str
    created_at: datetime


class SuggestionOut(Out):
    content: str
    suppressed_reason: str
    created_at: datetime


class RunDetail(RunOut):
    events: list[EventOut]
    handoff: HandoffOut | None
    suggestion: SuggestionOut | None


class AgentInfo(Out):
    provider: str
    model: str
    simulated: bool
    mode: str


@router.get("/agent/info")
async def agent_info(request: Request, _: CurrentPrincipal) -> AgentInfo:
    runtime: Runtime = request.app.state.runtime
    return AgentInfo(
        provider=runtime.provider.name,
        model=runtime.model_label(),
        simulated=runtime.provider.simulated,
        mode=runtime.settings.agent_mode,
    )


@router.get("/conversations")
async def list_conversations(db: DB, principal: CurrentPrincipal) -> list[ConversationState]:
    rows = await db.scalars(
        select(Conversation)
        .where(Conversation.tenant_id == principal.tenant_id)
        .order_by(Conversation.last_message_at.desc())
        .limit(50)
    )
    return [ConversationState.model_validate(r) for r in rows]


async def _locked(db: AsyncSession, tenant_id: UUID, conversation_id: UUID) -> Conversation:
    conversation = await db.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id, Conversation.tenant_id == tenant_id)
        .with_for_update()
    )
    if conversation is None:
        raise HTTPException(404, "Conversation not found")
    return conversation


def _audit(db: AsyncSession, conversation: Conversation, user_id: UUID, action: str) -> None:
    db.add(
        AuditLog(
            tenant_id=conversation.tenant_id,
            actor_type="user",
            actor_id=str(user_id),
            action=action,
            target=str(conversation.id),
            detail={},
        )  # fmt: skip
    )


@router.post("/conversations/{conversation_id}/takeover")
async def takeover(conversation_id: UUID, db: DB, principal: CurrentPrincipal) -> ConversationState:
    """A person takes over. The version bump invalidates any AI turn already in flight."""
    conversation = await _locked(db, principal.tenant_id, conversation_id)
    if conversation.status == "resolved":
        raise HTTPException(409, "This conversation is resolved")
    if conversation.owner_user_id not in (None, principal.user_id):
        raise HTTPException(409, "Another operator already owns this conversation")
    if conversation.owner_user_id != principal.user_id:
        conversation.owner_type, conversation.owner_user_id = "human", principal.user_id
        conversation.status = "escalated"
        conversation.version += 1
        conversation.ownership_epoch += 1
        # Anything not yet sent is withdrawn. A request already being sent cannot be recalled.
        await reject_unsent(
            db, conversation.id, "human_takeover", Actor("user", str(principal.user_id))
        )
        handoffs = await db.scalars(
            select(Handoff).where(
                Handoff.conversation_id == conversation.id, Handoff.accepted_by.is_(None)
            )
        )
        for handoff in handoffs:
            handoff.accepted_by, handoff.accepted_at = principal.user_id, datetime.now(UTC)
        _audit(db, conversation, principal.user_id, "conversation.taken_over")
    await db.flush()
    return ConversationState.model_validate(conversation)


@router.post("/conversations/{conversation_id}/release")
async def release(conversation_id: UUID, db: DB, principal: CurrentPrincipal) -> ConversationState:
    conversation = await _locked(db, principal.tenant_id, conversation_id)
    if conversation.status == "resolved":
        raise HTTPException(409, "This conversation is resolved. Reopen it first.")
    if conversation.owner_type != "human":
        raise HTTPException(409, "The AI already owns this conversation")
    if principal.role == "operator" and conversation.owner_user_id != principal.user_id:
        raise HTTPException(403, "Operators can release only conversations they own")
    conversation.owner_type, conversation.owner_user_id = "ai", None
    conversation.status = "open"
    conversation.version += 1  # a turn started before the takeover stays stale
    conversation.ownership_epoch += 1  # and so does anything authorized before it
    _audit(db, conversation, principal.user_id, "conversation.released")
    await db.flush()
    return ConversationState.model_validate(conversation)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def remove_conversation(
    conversation_id: UUID,
    db: DB,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    """Permanently deletes the conversation, its actions, traces and LangGraph checkpoints."""
    conversation = await _locked(db, principal.tenant_id, conversation_id)
    try:
        await delete_conversation(db, conversation, principal.user_id)
    except DeletionBlocked as exc:
        raise HTTPException(409, str(exc)) from None
    return Response(status_code=204)


@router.get("/runs")
async def list_runs(
    db: DB, principal: CurrentPrincipal, conversation_id: UUID | None = None
) -> list[RunOut]:
    query = select(AgentRun).where(AgentRun.tenant_id == principal.tenant_id)
    if conversation_id:
        query = query.where(AgentRun.conversation_id == conversation_id)
    rows = await db.scalars(query.order_by(AgentRun.created_at.desc()).limit(50))
    return [RunOut.model_validate(r) for r in rows]


@router.get("/runs/{run_id}")
async def run_detail(run_id: UUID, db: DB, principal: CurrentPrincipal) -> RunDetail:
    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.tenant_id == principal.tenant_id)
    )
    if run is None:
        raise HTTPException(404, "Run not found")
    events = await db.scalars(
        select(TraceEvent).where(TraceEvent.run_id == run.id).order_by(TraceEvent.id)
    )
    handoff = await db.scalar(select(Handoff).where(Handoff.run_id == run.id))
    suggestion = await db.scalar(
        select(OperatorSuggestion).where(OperatorSuggestion.run_id == run.id)
    )
    return RunDetail(
        **RunOut.model_validate(run).model_dump(),
        events=[EventOut.model_validate(e) for e in events],
        handoff=HandoffOut.model_validate(handoff) if handoff else None,
        suggestion=SuggestionOut.model_validate(suggestion) if suggestion else None,
    )


@router.post("/runs/{run_id}/resume")
async def resume_run(
    run_id: UUID,
    request: Request,
    settings: Config,
    credentials: Bearer,
    x_tenant_id: Annotated[UUID | None, Header()] = None,
) -> dict[str, Any]:
    """Resume from the last checkpoint. Authentication runs in its own short transaction so
    none is held while models run."""
    runtime: Runtime = request.app.state.runtime
    async with runtime.sessions() as db, db.begin():
        identity = await get_identity(request, db, settings, credentials)
        principal = await get_principal(db, identity, x_tenant_id)
    return await resume(runtime, principal.tenant_id, run_id)
