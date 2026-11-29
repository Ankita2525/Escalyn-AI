"""The harness must never flatter the system: every scheduled run counts, thin samples
report no percentile, and unreported token usage stays unreported."""

from collections import Counter
from types import SimpleNamespace

from app.evals.cases import CASES
from app.evals.harness import (
    comparison,
    diagnostics,
    failure_category,
    latency_summary,
    publishable,
    render,
    summarize,
)


def row(case: str, mode: str = "multi", passed: bool = True, **extra: object) -> dict:  # type: ignore[type-arg]
    category = next(c.category for c in CASES if c.id == case)
    base = {
        "case": case, "category": category, "mode": mode, "repeat": 1, "passed": passed,
        "problem": None if passed else "x", "failure_category": None if passed else "expectation",
        "safety_failures": [], "unsafe_actions": 0, "model_calls": 2, "tokens_in": None,
        "tokens_out": None, "turn_latency_ms": [10], "tool_calls": {},
    }  # fmt: skip
    return {**base, **extra}


def test_unstarted_and_rate_limited_runs_stay_in_the_denominator() -> None:
    skipped = {
        "case": "cancel", "category": "transaction", "mode": "multi", "repeat": 1,
        "passed": False, "problem": "quota exhausted", "failure_category": "not_run",
    }  # fmt: skip
    limited = row("tracking", passed=False, failure_category="provider_rate_limited")
    summary = summarize([row("return_window"), limited, skipped])
    assert (summary["scheduled_runs"], summary["attempted_runs"]) == (3, 2)
    assert summary["pass_rate_of_scheduled"] == 0.333
    assert summary["failure_categories"] == {"provider_rate_limited": 1, "not_run": 1}


def test_unreported_usage_is_not_zero_and_thin_samples_have_no_percentile() -> None:
    summary = summarize([row("tracking")])
    assert summary["tokens_in"] is None and summary["model_calls"] == 2
    assert latency_summary([1, 2, 3, 4])["p50_ms"] is None
    five = latency_summary([5, 1, 4, 2, 3])
    assert five["p50_ms"] == 3 and five["p95_ms"] is None
    assert latency_summary(list(range(1, 21)))["p95_ms"] == 19


def test_failure_categories_never_hide_safety() -> None:
    limited = Counter(rate_limited=1)
    assert failure_category("x", ["leak"], limited) == "safety"
    assert failure_category("x", [], limited) == "provider_rate_limited"
    assert failure_category(None, [], limited) is None  # recovered: passed
    assert failure_category("harness: KeyError", [], Counter()) == "harness_error"
    assert failure_category("wrong", [], Counter()) == "expectation"


def test_comparison_reports_where_each_design_wins_and_skips_shared_paths() -> None:
    rows = [
        row("return_window", "multi", False), row("return_window", "single"),
        row("damaged_item", "multi"), row("damaged_item", "single", False),
        row("copilot", "multi"),
    ]  # fmt: skip
    result = comparison(rows, [c for c in CASES if c.id in {r["case"] for r in rows}])
    assert result["single_better"] == ["return_window"]
    assert result["multi_better"] == ["damaged_item"] and result["cases"] == 2


def test_simulation_reports_are_labelled() -> None:
    rows = [row("tracking")]
    report = {
        "kind": "deterministic_simulation", "label": "DETERMINISTIC SIMULATION (mock model)",
        "started_at": "2026-01-01T00:00:00+00:00", "stopped_early": False,
        "config": {"provider": "mock", "model": "mock", "embeddings": "hash (simulation)",
                   "repeats": 1, "cases": 1},
        "summary": {"multi": summarize(rows)}, "comparison": None, "runs": rows,
    }  # fmt: skip
    text = render(report)
    assert "DETERMINISTIC SIMULATION" in text and "say nothing about real model" in text
    assert "not reported" in text


def test_every_required_category_has_a_case() -> None:
    assert {c.category for c in CASES} >= {
        "intent_routing", "answer", "completeness", "abstention", "multi_intent",
        "verification", "transaction", "handoff", "copilot", "prompt_injection",
        "tenant_isolation", "recovery", "duplicate_prevention",
    }  # fmt: skip
    assert len({c.id for c in CASES}) == len(CASES)


def test_failed_runs_keep_routing_retrieval_and_judgement_for_diagnosis() -> None:
    """The throwaway tenant is deleted after each run, so a failure must carry its own
    evidence: trace events and the supervisor/knowledge/verifier outputs (Phase 6 §8.3)."""
    events = [
        SimpleNamespace(kind="node", agent="supervisor", name="routing", status="ok",
                        attrs={"intent": "multi", "mode": "parallel"}),
        SimpleNamespace(kind="tool", agent="knowledge", name="search_knowledge", status="ok",
                        attrs={"sufficient": True, "passages": [{"ref": "1"}]}),
        SimpleNamespace(kind="checkpoint", agent="graph", name="save", status="ok", attrs={}),
    ]  # fmt: skip
    outputs = [
        ("supervisor", '{"knowledge_query": "What is the return window?"}'),
        ("knowledge", '{"status": "insufficient"}'),
        ("transaction", '{"operation": "track_order", "order_ref": "A-1003"}'),
        ("knowledge", "x" * 5000),
    ]
    found = diagnostics(events, outputs)
    assert [e["name"] for e in found["trace"]] == ["routing", "search_knowledge"]
    assert found["trace"][1]["attrs"]["passages"] == [{"ref": "1"}]
    assert [o["role"] for o in found["model_outputs"]] == ["supervisor", "knowledge", "knowledge"]
    assert "return window" in found["model_outputs"][0]["output"]
    assert len(found["model_outputs"][2]["output"]) <= 2000


def test_only_complete_runs_are_published() -> None:
    """A run cut short by the provider is kept in the report files but never shown on the
    Analytics page as if it were a result (Phase 6 Mac verification)."""
    done = {"multi": summarize([row("tracking")]), "single": summarize([row("tracking")])}
    assert publishable({"stopped_early": False, "summary": done})
    limited = summarize(
        [row("tracking"), row("cancel", passed=False, failure_category="provider_rate_limited")]
    )
    assert not publishable({"stopped_early": False, "summary": {**done, "single": limited}})
    assert not publishable({"stopped_early": True, "summary": done})
    failing = summarize([row("tracking", passed=False)])  # a genuine failure is a result
    assert publishable({"stopped_early": False, "summary": {"multi": failing}})
