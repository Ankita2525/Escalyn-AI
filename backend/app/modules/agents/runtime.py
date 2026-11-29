"""Turn lifecycle: claim the conversation, run the graph, recover interrupted turns.

No database transaction is open while a model is running: the claim commits first, the graph
opens short transactions, and publish re-validates everything.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import structlog
from fastapi import HTTPException
from langchain_core.runnables import RunnableConfig
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import set_context
from app.models import Action, AgentRun, Conversation, Message
from app.modules.actions.executor import Engine
from app.modules.actions.service import history_lines
from app.modules.actions.store import UNSENT_STATES, reject_unsent
from app.modules.actions.workflow import advance
from app.modules.agents.budget import Budget
from app.modules.agents.checkpoint import tenant_checkpointer, thread_id
from app.modules.agents.deps import TurnDeps
from app.modules.agents.graph import build_graph
from app.modules.agents.llm.base import LLMProvider
from app.modules.agents.publish import publish
from app.modules.agents.specialists import (
    build_handoff,
    fallback_draft,
    handoff_message,
)
from app.modules.agents.state import TurnState
from app.modules.agents.supervisor import FAILED_OUTCOMES
from app.modules.agents.trace import Tracer
from app.modules.integrations.commerce import HttpCommerceAdapter
from app.modules.knowledge.embeddings import Embedder

HISTORY_MESSAGES = 6
HISTORY_CHARS = 500
WITHHELD = "[assistant reply containing account details, withheld]"


@dataclass(frozen=True)
class Claim:
    """Permission to execute one turn, held until the lease expires."""

    tenant_id: UUID
    run_id: UUID
    lease_owner: str


@dataclass(frozen=True)
class Runtime:
    settings: Settings
    provider: LLMProvider
    sessions: async_sessionmaker[AsyncSession]
    embedder: Callable[[], Embedder]
    commerce: HttpCommerceAdapter

    @property
    def engine(self) -> Engine:
        return Engine(self.settings, self.sessions, self.commerce)

    def model_label(self) -> str:
        if self.provider.simulated:
            return str(getattr(self.provider, "model", "simulated"))
        return self.settings.llm_model


async def start_run(
    db: AsyncSession,
    runtime: Runtime,
    conversation: Conversation,
    message: Message,
    session_id: UUID,
) -> Claim:
    """Call with the conversation row locked, after the customer message was added and the
    version bumped. The partial unique index backs up the check."""
    settings = runtime.settings
    claim = Claim(conversation.tenant_id, uuid4(), uuid4().hex)
    assert message.turn_id is not None  # noqa: S101
    db.add(
        AgentRun(
            id=claim.run_id,
            tenant_id=claim.tenant_id,
            conversation_id=conversation.id,
            turn_id=message.turn_id,
            input_message_id=message.id,
            session_id=session_id,
            mode=settings.agent_mode,
            provider=runtime.provider.name,
            model=runtime.model_label(),
            simulated=runtime.provider.simulated,
            expected_version=conversation.version,
            lease_owner=claim.lease_owner,
            lease_expires_at=datetime.now(UTC)
            + timedelta(seconds=settings.agent_run_lease_seconds),
        )  # fmt: skip
    )
    return claim


class TurnInProgress(HTTPException):
    """The only 409 a client may retry by itself: nothing was stored."""

    code = "turn_in_progress"

    def __init__(self) -> None:
        super().__init__(
            409, "The assistant is still replying to your last message. Try again shortly."
        )


async def release_stale_runs(db: AsyncSession, conversation_id: UUID) -> None:
    """Call with the conversation row locked. A live turn blocks the new one; a dead or
    interrupted one is abandoned so the customer is never stuck."""
    runs = await db.scalars(
        select(AgentRun)
        .where(
            AgentRun.conversation_id == conversation_id,
            AgentRun.status.in_(["running", "interrupted"]),
        )
        .with_for_update()
    )
    for run in runs:
        live = run.status == "running" and (
            run.lease_expires_at is not None and run.lease_expires_at > datetime.now(UTC)
        )
        if live:
            raise TurnInProgress()
        run.status, run.lease_owner, run.finished_at = "abandoned", None, datetime.now(UTC)
        await reject_unsent(db, conversation_id, "turn_suppressed", run_id=run.id)
    await db.flush()


async def _load_inputs(db: AsyncSession, run: AgentRun) -> dict[str, Any]:
    message = await db.get(Message, run.input_message_id)
    assert message is not None  # noqa: S101
    history = await db.scalars(
        select(Message)
        .where(
            Message.conversation_id == run.conversation_id,
            Message.created_at < message.created_at,
            Message.role.in_(["customer", "ai", "operator"]),  # all customer-visible
        )
        .order_by(Message.created_at.desc())
        .limit(HISTORY_MESSAGES)
    )
    previous = await db.scalars(
        select(AgentRun.outcome)
        .where(
            AgentRun.conversation_id == run.conversation_id,
            AgentRun.id != run.id,
            AgentRun.status == "completed",
        )
        .order_by(AgentRun.created_at.desc())
        .limit(5)
    )
    failures = 0
    for outcome in previous:
        if outcome not in FAILED_OUTCOMES:
            break
        failures += 1
    return {
        "turn_id": str(run.turn_id),
        "message": message.content,
        "history": [
            # Verified account data is shown to the customer, never sent to a model.
            {
                "role": m.role,
                "content": WITHHELD if m.sensitive else m.content[:HISTORY_CHARS],
            }
            for m in reversed(history.all())
        ],
        "prior_failures": failures,
        "routing": None,
    }


def _deps(runtime: Runtime, claim: Claim, run: AgentRun) -> TurnDeps:
    s = runtime.settings
    budget = Budget(
        s.agent_max_hops, s.agent_max_llm_calls, s.agent_max_tool_calls, s.agent_max_tokens,
        s.agent_turn_deadline_seconds,
        # Counters survive resumes; the deadline restarts, and attempts are capped.
        hops=run.hops, llm_calls=run.llm_calls, tool_calls=run.tool_calls,
        tokens_in=run.tokens_in, tokens_out=run.tokens_out,
    )  # fmt: skip
    return TurnDeps(
        settings=s, provider=runtime.provider, sessions=runtime.sessions,
        embedder=runtime.embedder,
        tracer=Tracer(runtime.sessions, claim.tenant_id, claim.run_id), budget=budget,
        tenant_id=claim.tenant_id, conversation_id=run.conversation_id, run_id=claim.run_id,
        lease_owner=claim.lease_owner, turn_id=run.turn_id, session_id=run.session_id,
        commerce=runtime.commerce,
    )  # fmt: skip


async def execute(runtime: Runtime, claim: Claim) -> dict[str, Any]:
    """Run (or resume) the graph. Returns the publication result."""
    async with runtime.sessions() as db, db.begin():
        await set_context(db, tenant_id=claim.tenant_id)
        run = await db.get(AgentRun, claim.run_id)
        if run is None or run.lease_owner != claim.lease_owner:
            return {"status": "lost_lease"}
        inputs = await _load_inputs(db, run)
        thread = thread_id(claim.tenant_id, run.conversation_id, run.turn_id)
        attempt, mode = run.attempts, run.mode
        deps = _deps(runtime, claim, run)
    result: dict[str, Any] = {"status": "interrupted"}
    error_code: str | None = None
    try:
        async with asyncio.timeout(runtime.settings.agent_turn_deadline_seconds + 10):
            async with tenant_checkpointer(runtime.settings.database_url, claim.tenant_id) as saver:
                graph = build_graph(deps, mode).compile(checkpointer=saver)
                config: RunnableConfig = {
                    "configurable": {"thread_id": thread},
                    "recursion_limit": 25,  # backstop behind the hop budget and loop guard
                }
                snapshot = await graph.aget_state(config)
                resuming = bool(snapshot.next)
                if attempt > 1:
                    await deps.tracer.record(
                        "checkpoint", "runtime", "resume", attempt=attempt,
                        from_checkpoint=resuming, pending_nodes=list(snapshot.next),
                    )  # fmt: skip
                state = await graph.ainvoke(
                    None if resuming else cast(TurnState, inputs),
                    config,
                    durability="sync",  # persisted before the next step starts
                )
        result = state.get("publication") or result
    except Exception as exc:  # crash, database error, hard timeout
        error_code = type(exc).__name__
        structlog.get_logger().error("agent_turn_failed", error_type=error_code)
    finally:
        await _save_usage(runtime, claim, deps.budget, error_code)
    if result.get("status") == "published":
        await start_action_workflows(runtime, claim)
    return result


async def start_action_workflows(runtime: Runtime, claim: Claim) -> None:
    """Only after the reply is published: each proposal gets its durable workflow, which
    pauses for confirmation or, for an action that needs none, executes."""
    async with runtime.sessions() as db, db.begin():
        await set_context(db, tenant_id=claim.tenant_id)
        ids = (
            await db.scalars(
                select(Action.id).where(
                    Action.run_id == claim.run_id, Action.state.in_(UNSENT_STATES)
                )
            )
        ).all()
    for action_id in ids:
        await advance(runtime.engine, claim.tenant_id, action_id)


async def _save_usage(
    runtime: Runtime, claim: Claim, budget: Budget, error_code: str | None
) -> None:
    async with runtime.sessions() as db, db.begin():
        await set_context(db, tenant_id=claim.tenant_id)
        run = await db.scalar(select(AgentRun).where(AgentRun.id == claim.run_id).with_for_update())
        if run is None:
            return
        if run.status == "running" and run.lease_owner == claim.lease_owner:
            run.status, run.lease_owner = "interrupted", None  # resumable
            run.error_code = error_code or "incomplete"
        elif run.status not in ("completed", "suppressed"):
            return  # another worker owns it now; its counters win
        run.hops, run.llm_calls = budget.hops, budget.llm_calls
        run.tool_calls = budget.tool_calls
        run.tokens_in, run.tokens_out = budget.tokens_in, budget.tokens_out


async def resume(runtime: Runtime, tenant_id: UUID, run_id: UUID) -> dict[str, Any]:
    """Recover an interrupted turn, or one whose process died (expired lease)."""
    now = datetime.now(UTC)
    async with runtime.sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        conversation_id = await db.scalar(
            select(AgentRun.conversation_id).where(AgentRun.id == run_id)
        )
        if conversation_id is None:
            raise HTTPException(404, "Run not found")
        conversation = await db.scalar(
            select(Conversation).where(Conversation.id == conversation_id).with_for_update()
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
        assert run is not None and conversation is not None  # noqa: S101
        expired = run.status == "running" and (
            run.lease_expires_at is None or run.lease_expires_at <= now
        )
        if run.status != "interrupted" and not expired:
            raise HTTPException(409, f"This run cannot be resumed (status: {run.status})")
        if conversation.owner_type != "ai" or conversation.version != run.expected_version:
            run.status, run.lease_owner, run.finished_at = "abandoned", None, now
            await reject_unsent(db, conversation.id, "turn_suppressed", run_id=run.id)
            return {"status": "abandoned", "reason": "conversation_changed"}
        claim = Claim(tenant_id, run.id, uuid4().hex)
        exhausted = run.attempts >= runtime.settings.agent_max_attempts
        run.status, run.lease_owner = "running", claim.lease_owner
        run.lease_expires_at = now + timedelta(seconds=runtime.settings.agent_run_lease_seconds)
        if not exhausted:
            run.attempts += 1
        deps = _deps(runtime, claim, run)
        inputs = await _load_inputs(db, run)
        actions = await history_lines(db, run.conversation_id)
    if not exhausted:
        return await execute(runtime, claim)
    # Give up safely: hand the conversation to a person, using rules only.
    reasons = ["recovery_exhausted"]
    state = await publish(
        deps,
        {
            "draft": {"kind": "handoff", "text": handoff_message(reasons), "citations": [],
                      "outcome": "escalated"},
            "handoff": build_handoff(
                reasons, fallback_draft(inputs["message"]), {}, "fallback_rules", actions
            ),
        },
    )  # fmt: skip
    publication: dict[str, Any] = state["publication"]
    return publication
