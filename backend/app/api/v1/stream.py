"""Live updates (SSE). Credentials travel in the Authorization header, never in the URL, so
browsers must read these with fetch() rather than EventSource. The only query parameter is
the cursor, which is not a secret."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import tokens
from app.auth.deps import Bearer, Config, get_customer, get_identity, get_principal, unauthorized
from app.models import ConversationEvent
from app.modules.agents.runtime import Runtime
from app.modules.conversations.service import get_owned_conversation
from app.modules.events.stream import StreamLimiter, event_stream

router = APIRouter(tags=["live updates"])
Cursor = Annotated[int | None, Query(ge=0, le=2**62)]


def _state(request: Request) -> tuple[Runtime, StreamLimiter]:
    return request.app.state.runtime, request.app.state.streams


@router.get("/public/conversations/{conversation_id}/events")
async def customer_events(
    conversation_id: UUID,
    request: Request,
    settings: Config,
    credentials: Bearer,
    after: Cursor = None,
) -> StreamingResponse:
    if credentials is None:
        raise unauthorized()
    try:
        session_id, _ = tokens.decode_customer_token(credentials.credentials, settings)
    except tokens.InvalidToken:
        raise unauthorized() from None

    async def authorize(db: AsyncSession) -> list[object]:
        customer = await get_customer(db, settings, credentials)
        await get_owned_conversation(db, customer, conversation_id)
        return [
            ConversationEvent.tenant_id == customer.tenant_id,
            ConversationEvent.conversation_id == conversation_id,
            ConversationEvent.audience == "customer",  # row-level security says so too
        ]

    runtime, limiter = _state(request)
    return await event_stream(
        request, runtime.sessions, settings, limiter, f"customer:{session_id}", authorize,
        customer=True, after=after,
    )  # fmt: skip


@router.get("/events")
async def staff_events(
    request: Request,
    settings: Config,
    credentials: Bearer,
    after: Cursor = None,
    x_tenant_id: Annotated[UUID | None, Header()] = None,
) -> StreamingResponse:
    runtime, limiter = _state(request)
    async with runtime.sessions() as db, db.begin():
        identity = await get_identity(request, db, settings, credentials)
        first = await get_principal(db, identity, x_tenant_id)

    async def authorize(db: AsyncSession) -> list[object]:
        # Token expiry and membership are re-checked on every poll.
        identity = await get_identity(request, db, settings, credentials)
        principal = await get_principal(db, identity, first.tenant_id)
        return [ConversationEvent.tenant_id == principal.tenant_id]

    return await event_stream(
        request, runtime.sessions, settings, limiter, f"staff:{first.user_id}", authorize,
        customer=False, after=after,
    )  # fmt: skip
