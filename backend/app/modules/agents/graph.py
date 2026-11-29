"""The LangGraph StateGraph.

START → guard_input ─┬─ mandatory rule ─────────────────────────────┐
                     └─ supervisor ─┬─ Send(knowledge)  ─┐         │
                          ▲         ├─ Send(transaction)─┴→ review ─┼→ escalation ─┐
                          └──────────┼──────────────────────┘       │              │
                                     └─ synthesize ─────────────────┘              │
                                            └──────────────→ output_guard → publish → END

Two Sends in one step run concurrently and `review` waits for both. A checkpoint is saved
after every step; if a branch crashes, the successful branch's writes are kept and only the
failed one runs again on resume.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app.modules.agents.deps import TurnDeps
from app.modules.agents.publish import publish
from app.modules.agents.rules import (
    citation_failure,
    claims_completed_action,
    looks_like_injection,
    mandatory_escalation,
)
from app.modules.agents.single import single_agent
from app.modules.agents.specialists import escalation_agent, knowledge_agent, transaction_agent
from app.modules.agents.state import TurnState
from app.modules.agents.supervisor import HUMAN_OFFER, supervisor, synthesize

NodeFn = Callable[[TurnDeps, TurnState], Awaitable[dict[str, Any]]]
SAFE_FALLBACK = f"I can't give a reliable answer to that. {HUMAN_OFFER}"


async def guard_input(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    reasons = mandatory_escalation(state["message"])
    flagged = looks_like_injection(state["message"])
    await deps.tracer.record(
        "policy", "guard", "input_rules", "triggered" if reasons else "ok",
        mandatory_escalation=reasons, injection_signal=flagged,
    )  # fmt: skip
    return {"escalation_reasons": reasons}


async def review(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    """Join point after specialists; the routing function applies escalation rules."""
    return {}


async def output_guard(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    draft = state["draft"]
    assert draft is not None  # noqa: S101
    problems = []
    if draft["kind"] == "answer":
        knowledge = state.get("results", {}).get("knowledge", {})
        if citation_failure(draft["citations"], knowledge.get("evidence", [])):
            problems.append("citation_not_in_evidence")
        # A chat turn can only PROPOSE actions, so it can never truthfully say one was
        # completed. Verified completion notices come from modules/actions/outcomes.py,
        # which requires a 'succeeded' action with a verified re-read.
        if claims_completed_action(draft["text"]):
            problems.append("claims_completed_action")
    await deps.tracer.record(
        "policy", "guard", "output_rules", "blocked" if problems else "ok", problems=problems
    )
    if problems:
        return {"draft": {"kind": "answer", "text": SAFE_FALLBACK, "citations": [],
                          "outcome": "abstained"}}  # fmt: skip
    return {}


def _after_guard(mode: str) -> Callable[[TurnState], str]:
    def route(state: TurnState) -> str:
        if state.get("escalation_reasons"):
            return "escalation"
        return "single_agent" if mode == "single" else "supervisor"

    return route


def _dispatch(state: TurnState) -> str | list[Send]:
    if state.get("escalation_reasons"):
        return "escalation"
    if not state.get("dispatch"):
        return "synthesize"
    # Each Send carries its own task. This is how one or several agents are started.
    return [Send(t["agent"], {**state, "task": t}) for t in state["dispatch"]]


def _escalate_or(target: str) -> Callable[[TurnState], str]:
    return lambda state: "escalation" if state.get("escalation_reasons") else target


def build_graph(deps: TurnDeps, mode: str) -> "StateGraph[TurnState, None, TurnState, TurnState]":
    graph: StateGraph[TurnState, None, TurnState, TurnState] = StateGraph(TurnState)

    def add(name: str, fn: NodeFn) -> None:
        async def node(state: TurnState) -> dict[str, Any]:
            started = datetime.now(UTC)
            try:
                update = await fn(deps, state)
            except Exception as exc:
                await deps.tracer.record(
                    "error", name, "node_failed", "error", started=started,
                    error_type=type(exc).__name__,
                )  # fmt: skip
                raise
            await deps.tracer.record("node", name, name, started=started)
            return update

        graph.add_node(name, node)

    for name, fn in [
        ("guard_input", guard_input), ("supervisor", supervisor),
        ("knowledge", knowledge_agent), ("transaction", transaction_agent),
        ("review", review), ("single_agent", single_agent), ("synthesize", synthesize),
        ("escalation", escalation_agent), ("output_guard", output_guard), ("publish", publish),
    ]:  # fmt: skip
        add(name, fn)

    graph.add_edge(START, "guard_input")
    graph.add_conditional_edges(
        "guard_input", _after_guard(mode), ["escalation", "supervisor", "single_agent"]
    )
    graph.add_conditional_edges(
        "supervisor", _dispatch, ["knowledge", "transaction", "escalation", "synthesize"]
    )
    graph.add_edge("knowledge", "review")
    graph.add_edge("transaction", "review")
    graph.add_conditional_edges("review", _escalate_or("supervisor"), ["escalation", "supervisor"])
    graph.add_conditional_edges(
        "single_agent", _escalate_or("synthesize"), ["escalation", "synthesize"]
    )
    graph.add_conditional_edges(
        "synthesize", _escalate_or("output_guard"), ["escalation", "output_guard"]
    )
    graph.add_edge("escalation", "output_guard")
    graph.add_edge("output_guard", "publish")
    graph.add_edge("publish", END)
    return graph
