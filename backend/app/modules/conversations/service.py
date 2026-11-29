from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import CustomerPrincipal
from app.models import Conversation


def owned_by(customer: CustomerPrincipal) -> ColumnElement[bool]:
    """The single definition of which conversations a customer may touch."""
    mine = Conversation.session_id == customer.session_id
    if customer.verified and customer.customer_id:
        mine = mine | (Conversation.customer_id == customer.customer_id)
    return (Conversation.tenant_id == customer.tenant_id) & mine


async def get_owned_conversation(
    db: AsyncSession, customer: CustomerPrincipal, conversation_id: UUID, *, lock: bool = False
) -> Conversation:
    query = select(Conversation).where(Conversation.id == conversation_id, owned_by(customer))
    if lock:
        query = query.with_for_update()
    conversation = await db.scalar(query)
    if conversation is None:
        # 404, not 403: don't confirm that someone else's conversation exists.
        raise HTTPException(404, "Conversation not found")
    return conversation
