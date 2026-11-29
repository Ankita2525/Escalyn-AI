"""Everything a turn needs that must NOT be checkpointed (connections, clients, counters)."""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.modules.agents.budget import Budget
from app.modules.agents.llm.base import LLMProvider
from app.modules.agents.trace import Tracer
from app.modules.integrations.commerce import HttpCommerceAdapter
from app.modules.knowledge.embeddings import Embedder


@dataclass
class TurnDeps:
    settings: Settings
    provider: LLMProvider
    sessions: async_sessionmaker[AsyncSession]
    embedder: Callable[[], Embedder]
    tracer: Tracer
    budget: Budget
    tenant_id: UUID  # from the authenticated principal; tools never read it from model output
    conversation_id: UUID
    run_id: UUID
    lease_owner: str  # fencing token: only its holder may publish
    turn_id: UUID
    session_id: UUID | None  # the customer session that sent this turn's message
    commerce: HttpCommerceAdapter
