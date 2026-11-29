"""Customer (widget) routes. The tenant comes from the signed session, never from the client."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import schemas as s
from app.auth import tokens
from app.auth.deps import DB, Bearer, Config, CurrentCustomer, get_customer
from app.db import set_context
from app.models import AgentRun, Conversation, CustomerSession, Message
from app.modules.agents.runtime import Runtime, execute, release_stale_runs, start_run
from app.modules.conversations.limits import (
    check_conversation_allowed,
    check_message_allowed,
    check_session_allowed,
    check_turn_allowed,
)
from app.modules.conversations.service import get_owned_conversation, owned_by
from app.modules.support.ownership import request_human
from app.modules.voice.policy import speakable

router = APIRouter(prefix="/public", tags=["public"])


@router.post("/sessions", status_code=201)
async def start_session(body: s.SessionIn, db: DB, settings: Config) -> s.SessionOut:
    tenant_id = await db.scalar(select(func.resolve_widget_key(body.widget_public_key)))
    if tenant_id is None:
        raise HTTPException(404, "Unknown widget key")
    await set_context(db, tenant_id=tenant_id)
    await check_session_allowed(db, settings, tenant_id)
    session_id = uuid4()
    token = tokens.issue_customer_token(session_id, tenant_id, settings)
    expires = datetime.now(UTC) + timedelta(seconds=settings.customer_token_ttl_seconds)
    db.add(
        CustomerSession(
            id=session_id,
            tenant_id=tenant_id,
            customer_id=None,
            token_hash=tokens.token_hash(token),
            expires_at=expires,
        )
    )
    return s.SessionOut(token=token, expires_at=expires)


@router.get("/conversations")
async def list_conversations(db: DB, customer: CurrentCustomer) -> list[s.ConversationOut]:
    rows = await db.scalars(
        select(Conversation)
        .where(owned_by(customer))
        .order_by(Conversation.last_message_at.desc())
        .limit(50)
    )
    return [s.ConversationOut.model_validate(r) for r in rows]


@router.post("/conversations", status_code=201)
async def create_conversation(
    db: DB, settings: Config, customer: CurrentCustomer
) -> s.ConversationOut:
    await check_conversation_allowed(db, settings, customer.session_id)
    conversation = Conversation(
        tenant_id=customer.tenant_id,
        session_id=customer.session_id,
        customer_id=customer.customer_id if customer.verified else None,
    )
    db.add(conversation)
    await db.flush()
    await db.refresh(conversation)
    return s.ConversationOut.model_validate(conversation)


@router.post("/sessions/end", status_code=204)
async def end_session(db: DB, customer: CurrentCustomer) -> Response:
    """ "End chat" in the widget: the token stops working at once, everywhere."""
    session = await db.get(CustomerSession, customer.session_id)
    assert session is not None  # noqa: S101
    session.revoked_at = datetime.now(UTC)
    session.verified, session.verified_until = False, None
    return Response(status_code=204)


async def _status(db: AsyncSession, conversation: Conversation) -> s.ConversationStatus:
    working = await db.scalar(
        select(AgentRun.id)
        .where(
            AgentRun.conversation_id == conversation.id,
            AgentRun.status == "running",
            AgentRun.lease_expires_at > datetime.now(UTC),
        )
        .limit(1)
    )
    return s.ConversationStatus(
        id=conversation.id,
        status=conversation.status,
        owner_type=conversation.owner_type,
        # A turn that can no longer publish is not "working" from the customer's side.
        assistant_working=working is not None and conversation.owner_type == "ai",
        last_message_at=conversation.last_message_at,
    )


@router.get("/conversations/{conversation_id}")
async def conversation_status(
    conversation_id: UUID, db: DB, customer: CurrentCustomer
) -> s.ConversationStatus:
    return await _status(db, await get_owned_conversation(db, customer, conversation_id))


@router.post("/conversations/{conversation_id}/human")
async def talk_to_a_person(
    conversation_id: UUID, db: DB, customer: CurrentCustomer
) -> s.ConversationStatus:
    """No model is involved, so this works during a live AI turn or a model outage."""
    conversation = await get_owned_conversation(db, customer, conversation_id, lock=True)
    await request_human(db, conversation, customer.session_id)
    await db.flush()
    await db.refresh(conversation)
    return await _status(db, conversation)


@router.get("/conversations/{conversation_id}/messages")
async def list_messages(
    conversation_id: UUID, db: DB, customer: CurrentCustomer
) -> list[s.MessageOut]:
    await get_owned_conversation(db, customer, conversation_id)
    rows = await db.scalars(
        select(Message)
        .where(Message.tenant_id == customer.tenant_id, Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc(), Message.id)
        .limit(200)
    )
    messages = list(reversed(rows.all()))
    turns = {m.turn_id for m in messages if _model_reply(m)}
    simulated: dict[UUID, bool] = {}
    if turns:
        runs = await db.execute(
            select(AgentRun.turn_id, func.bool_or(AgentRun.simulated))
            .where(AgentRun.tenant_id == customer.tenant_id, AgentRun.turn_id.in_(turns))
            .group_by(AgentRun.turn_id)
        )
        simulated = {turn: bool(flag) for turn, flag in runs.all()}
    return [
        s.MessageOut.model_validate(m).model_copy(
            update={
                "simulated_turn": simulated.get(m.turn_id)
                if m.turn_id and _model_reply(m)
                else None,
                "speakable": speakable(m),
            }
        )
        for m in messages
    ]


def _model_reply(m: Message) -> bool:
    """An AI message published by a model turn (action results are written by code)."""
    return m.role == "ai" and m.action_event is None and m.turn_id is not None


@router.post("/conversations/{conversation_id}/messages", status_code=201)
async def post_message(
    conversation_id: UUID,
    body: s.MessageIn,
    request: Request,
    settings: Config,
    credentials: Bearer,
) -> s.PostMessageOut:
    """Store the customer's message, then let the agents reply if the AI owns the conversation.

    Deliberately not using the request-wide `DB` dependency: its transaction would stay open
    while the model runs."""
    runtime: Runtime = request.app.state.runtime
    claim = None
    async with runtime.sessions() as db, db.begin():
        customer = await get_customer(db, settings, credentials)
        conversation = await get_owned_conversation(db, customer, conversation_id, lock=True)
        if body.client_id is not None:
            sent = await db.scalar(
                select(Message).where(
                    Message.conversation_id == conversation.id,
                    Message.role == "customer",
                    Message.client_id == body.client_id,
                )
            )
            if sent is not None:  # a retry: report it, never store or answer it twice
                if sent.content != body.content:
                    raise HTTPException(409, "This message id was already used")
                return s.PostMessageOut(
                    **s.MessageOut.model_validate(sent).model_dump(),
                    ai_status="duplicate",
                    simulated=runtime.provider.simulated,
                )
        if conversation.status == "resolved":
            raise HTTPException(409, "This conversation is resolved. Start a new one.")
        await check_message_allowed(db, settings, customer.session_id)
        ai_owned = conversation.owner_type == "ai"
        if ai_owned:
            await check_turn_allowed(db, settings, customer.tenant_id, customer.session_id)
            await release_stale_runs(db, conversation.id)  # 409 while a turn is live
        message = Message(
            tenant_id=customer.tenant_id,
            conversation_id=conversation.id,
            role="customer",  # role is fixed server-side
            content=body.content,
            turn_id=uuid4(),
            client_id=body.client_id,
        )
        db.add(message)
        conversation.version += 1
        conversation.last_message_at = datetime.now(UTC)
        await db.flush()
        await db.refresh(message)
        if ai_owned:
            claim = await start_run(db, runtime, conversation, message, customer.session_id)
        stored = s.MessageOut.model_validate(message)

    status: s.AiStatus = "human_owned"
    reply = None
    if claim:
        publication = await execute(runtime, claim)
        status = "interrupted"
        if publication["status"] == "suppressed":
            status = "suppressed"
        elif publication["status"] == "published":
            async with runtime.sessions() as db, db.begin():
                await set_context(db, tenant_id=claim.tenant_id)
                row = await db.get(Message, UUID(publication["message_id"]))
                run = await db.get(AgentRun, claim.run_id)
                assert row is not None and run is not None  # noqa: S101
                reply = s.MessageOut.model_validate(row).model_copy(
                    update={"simulated_turn": run.simulated if _model_reply(row) else None}
                )
                status = "handed_off" if run.outcome == "escalated" else "replied"
    return s.PostMessageOut(
        **stored.model_dump(), ai_status=status, reply=reply, simulated=runtime.provider.simulated
    )
