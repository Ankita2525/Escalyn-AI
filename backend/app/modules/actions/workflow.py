"""The durable action workflow: a small LangGraph graph per action, with `interrupt()`.

    START -> gate --(waiting)--> gate      pauses until confirm / approve / reject
                  --(authorized/executing)--> execute -> report -> END
                  --(anything else)---------> report -> END

Each action has its own checkpoint thread, "<tenant>:<conversation>:action-<id>". So a
pending confirmation never blocks the customer from sending new messages (chat turns use
their own per-turn threads).

The database is the source of truth. Resuming carries NO authority: the node ignores the
resume value and re-reads the action row. A forged or replayed resume therefore only makes
the graph look again; confirmation and approval are recorded by service.py after its own
checks, and executor.py revalidates everything before sending.
"""

import asyncio
from typing import Any, TypedDict
from uuid import UUID

import structlog
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select

from app.db import set_context
from app.models import Action
from app.modules.actions.executor import Engine, execute
from app.modules.actions.outcomes import report
from app.modules.actions.store import SYSTEM, WAITING_STATES, lock_action, transition, utcnow
from app.modules.agents.checkpoint import tenant_checkpointer

LOCK_TIMEOUT_SECONDS = 30


class ActionState(TypedDict, total=False):
    action_id: str
    status: str


def action_thread(tenant_id: UUID, conversation_id: UUID, action_id: UUID) -> str:
    return f"{tenant_id}:{conversation_id}:action-{action_id}"


async def current_state(engine: Engine, tenant_id: UUID, action_id: UUID) -> str:
    """The row's state, after expiring a stale wait."""
    async with engine.sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        locked = await lock_action(db, tenant_id, action_id)
        if locked is None:
            return "gone"
        action = locked[1]
        if action.state in WAITING_STATES and action.expires_at <= utcnow():
            await transition(db, action, "rejected", SYSTEM, "expired", error_code="expired")
        return action.state


def build_action_graph(
    engine: Engine, tenant_id: UUID
) -> "StateGraph[ActionState, None, ActionState, ActionState]":
    async def gate(state: ActionState) -> dict[str, Any]:
        action_id = UUID(state["action_id"])
        status = await current_state(engine, tenant_id, action_id)
        if status in WAITING_STATES:
            if status == "awaiting_approval":
                await report(engine, tenant_id, action_id)  # idempotent
            interrupt({"waiting_for": status})  # the resume value is deliberately ignored
            status = await current_state(engine, tenant_id, action_id)
        return {"status": status}

    async def run(state: ActionState) -> dict[str, Any]:
        status = await execute(engine, tenant_id, UUID(state["action_id"]))
        return {"status": status or "gone"}

    async def finish(state: ActionState) -> dict[str, Any]:
        await report(engine, tenant_id, UUID(state["action_id"]))
        return {}

    def after_gate(state: ActionState) -> str:
        if state["status"] in WAITING_STATES:
            return "gate"
        return "execute" if state["status"] in ("authorized", "executing") else "report"

    graph: StateGraph[ActionState, None, ActionState, ActionState] = StateGraph(ActionState)
    graph.add_node("gate", gate)
    graph.add_node("execute", run)
    graph.add_node("report", finish)
    graph.add_edge(START, "gate")
    graph.add_conditional_edges("gate", after_gate, ["gate", "execute", "report"])
    graph.add_edge("execute", "report")
    graph.add_edge("report", END)
    return graph


async def advance(engine: Engine, tenant_id: UUID, action_id: UUID) -> str:
    """Start, resume or recover the action's workflow. Safe to call any number of times.
    Failures are logged, never raised: the action row already holds the truth."""
    async with engine.sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        conversation_id = await db.scalar(
            select(Action.conversation_id).where(Action.id == action_id)
        )
    if conversation_id is None:
        return "gone"
    thread = action_thread(tenant_id, conversation_id, action_id)
    config: RunnableConfig = {"configurable": {"thread_id": thread}, "recursion_limit": 12}
    try:
        async with asyncio.timeout(LOCK_TIMEOUT_SECONDS * 2):
            async with tenant_checkpointer(engine.settings.database_url, tenant_id) as saver:
                # A session lock on this private autocommit connection (no open transaction)
                # serialises resumes of one workflow; closing the connection releases it.
                await saver.conn.execute(  # type: ignore[union-attr]
                    "SELECT pg_advisory_lock(hashtextextended(%s, 0))", (thread,)
                )
                graph = build_action_graph(engine, tenant_id).compile(checkpointer=saver)
                snapshot = await graph.aget_state(config)
                paused = any(task.interrupts for task in snapshot.tasks)
                given: Any
                if paused:
                    given = Command(resume="re-read")
                elif snapshot.next:
                    given = None  # crashed mid-node: continue from the checkpoint
                else:
                    given = {"action_id": str(action_id)}
                await graph.ainvoke(given, config, durability="sync")
    except Exception as exc:
        structlog.get_logger().error("action_workflow_failed", error_type=type(exc).__name__)
    return await current_state(engine, tenant_id, action_id)
