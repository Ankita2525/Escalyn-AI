"""Typed shared state. Only JSON-like values, so checkpoints deserialize without custom types.

Fields written by parallel branches need a reducer; without one LangGraph raises on two
writes in the same step, which is the behaviour we want for single-writer fields.
"""

from operator import add
from typing import Annotated, Any, TypedDict


def merge_results(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Each specialist owns one key. The same key with different content is a bug."""
    for key in left.keys() & right.keys():
        if left[key] != right[key]:
            raise ValueError(f"Conflicting results for agent '{key}'")
    return {**left, **right}


def union(left: list[str], right: list[str]) -> list[str]:
    return sorted(set(left) | set(right))


class TurnState(TypedDict, total=False):
    # inputs (written once)
    turn_id: str
    message: str
    history: list[dict[str, str]]
    prior_failures: int
    # planning (supervisor only)
    routing: dict[str, Any] | None
    queue: list[dict[str, Any]]
    dispatch: list[dict[str, Any]]
    signatures: Annotated[list[str], add]
    # per-branch input, set by Send
    task: dict[str, Any]
    # written by parallel branches
    results: Annotated[dict[str, Any], merge_results]
    escalation_reasons: Annotated[list[str], union]
    # output
    handoff: dict[str, Any] | None
    draft: dict[str, Any] | None
    publication: dict[str, Any] | None
