"""Operational analytics, computed on request from this tenant's own records. Nothing is
estimated or sampled, and there is no stored counter that could drift.

Definitions are returned with the numbers and documented in docs/analytics.md. A ratio with
an empty denominator is null, never 0 %. A percentile with too few samples is null.

The window selects a COHORT by creation time (a conversation, action or turn created inside
it) and reports its CURRENT state, so numerators can never exceed their denominators.
Evaluation results are a separate endpoint and are never mixed with operational activity.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text

from app.api.v1.schemas import Out
from app.auth.deps import DB, Principal, require_role

router = APIRouter(prefix="/analytics", tags=["analytics"])
Viewer = Annotated[Principal, Depends(require_role("admin", "manager"))]
Window = Literal["24h", "7d", "30d", "all"]
SPANS: dict[str, timedelta | None] = {
    "24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30), "all": None,
}  # fmt: skip
P50_MIN_SAMPLES, P95_MIN_SAMPLES = 5, 20


class Ratio(Out):
    numerator: int
    denominator: int
    rate: float | None  # null when the denominator is 0


def ratio(numerator: int, denominator: int) -> Ratio:
    rate = round(numerator / denominator, 4) if denominator else None
    return Ratio(numerator=numerator, denominator=denominator, rate=rate)


class ConversationStats(Out):
    started: int  # all conversations created in the window
    with_customer_message: int  # the denominator for every rate below
    empty: int
    owned_by_ai: int
    owned_by_human: int
    by_status: dict[str, int]
    handoff: Ratio
    resolved: Ratio
    resolved_without_a_person: Ratio
    per_day: list[tuple[str, int]]


class ActionStats(Out):
    created: int
    by_state: dict[str, int]
    completion: Ratio  # succeeded / (succeeded + failed)
    failure: Ratio  # failed / (succeeded + failed)
    not_performed: int  # rejected: declined, expired or withdrawn before sending
    open: int


class ApprovalStats(Out):
    requested: int
    approved: int
    rejected_by_staff: int
    closed_without_decision: int  # expired or withdrawn while waiting
    waiting: int


class RecoveryStats(Out):
    ever_unknown: int
    now_succeeded: int
    now_failed: int
    still_unknown: int
    other: int  # back in progress
    recovered: Ratio  # reached a definite result / ever unknown


class ModelGroup(Out):
    """One provider and model. Simulated (mock) turns are never mixed with real ones."""

    provider: str
    model: str
    mode: str
    simulated: bool
    turns: int
    model_calls: int
    turns_with_token_usage: int
    tokens_in: int | None
    tokens_out: int | None
    latency_samples: int
    latency_p50_ms: int | None
    latency_p95_ms: int | None


class TurnStats(Out):
    turns: int
    by_status: dict[str, int]
    by_outcome: dict[str, int]
    intents: dict[str, int]  # supervisor routing decisions (multi-agent turns only)
    agents: dict[str, int]  # turns in which each specialist ran at least once
    models: list[ModelGroup]


class Analytics(Out):
    window: Window
    since: datetime | None
    generated_at: datetime
    sandbox: bool = True
    conversations: ConversationStats
    actions: ActionStats
    approvals: ApprovalStats
    recovery: RecoveryStats
    turns: TurnStats


# Every query names the tenant explicitly, in addition to row-level security.
def _cohort(alias: str) -> str:
    return (
        f"{alias}.tenant_id = :t AND "
        f"(CAST(:since AS timestamptz) IS NULL OR {alias}.created_at >= :since)"
    )


CONVERSATIONS = f"""
SELECT c.status, c.owner_type,
  EXISTS (SELECT 1 FROM messages m WHERE m.tenant_id = c.tenant_id
          AND m.conversation_id = c.id AND m.role = 'customer') AS active,
  EXISTS (SELECT 1 FROM handoffs h WHERE h.tenant_id = c.tenant_id
          AND h.conversation_id = c.id) AS handed_off,
  EXISTS (SELECT 1 FROM messages m WHERE m.tenant_id = c.tenant_id
          AND m.conversation_id = c.id AND m.role = 'operator') AS person_replied,
  to_char(c.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day
FROM conversations c WHERE {_cohort("c")}"""  # noqa: S608 - fixed fragments only

ACTIONS = f"SELECT a.state, count(*) FROM actions a WHERE {_cohort('a')} GROUP BY a.state"  # noqa: S608

# One row per action that ever waited for approval, with how it left that state.
APPROVALS = f"""
SELECT leave.to_state, leave.actor_type, leave.reason
FROM actions a
JOIN LATERAL (SELECT 1 FROM action_transitions w WHERE w.tenant_id = a.tenant_id
  AND w.action_id = a.id AND w.to_state = 'awaiting_approval' LIMIT 1) asked ON true
LEFT JOIN LATERAL (SELECT x.to_state, x.actor_type, x.reason FROM action_transitions x
  WHERE x.tenant_id = a.tenant_id AND x.action_id = a.id
  AND x.from_state = 'awaiting_approval' ORDER BY x.id LIMIT 1) leave ON true
WHERE {_cohort("a")}"""  # noqa: S608

RECOVERY = f"""
SELECT a.state, count(*) FROM actions a WHERE {_cohort("a")}
AND EXISTS (SELECT 1 FROM action_transitions x WHERE x.tenant_id = a.tenant_id
  AND x.action_id = a.id AND x.to_state = 'unknown_outcome')
GROUP BY a.state"""  # noqa: S608

TURNS = f"""
SELECT r.status, r.outcome, count(*) FROM agent_runs r WHERE {_cohort("r")}
GROUP BY r.status, r.outcome"""  # noqa: S608

MODELS = f"""
SELECT r.provider, r.model, r.mode, r.simulated, count(*) AS turns,
  coalesce(sum(r.llm_calls), 0) AS model_calls,
  count(*) FILTER (WHERE r.tokens_in IS NOT NULL) AS with_usage,
  sum(r.tokens_in) AS tokens_in, sum(r.tokens_out) AS tokens_out,
  count(r.latency_ms) AS samples,
  percentile_disc(0.5) WITHIN GROUP (ORDER BY r.latency_ms) AS p50,
  percentile_disc(0.95) WITHIN GROUP (ORDER BY r.latency_ms) AS p95
FROM agent_runs r WHERE {_cohort("r")}
GROUP BY r.provider, r.model, r.mode, r.simulated
ORDER BY r.simulated, turns DESC"""  # noqa: S608

INTENTS = f"""
SELECT e.attrs->>'intent', count(*) FROM agent_runs r
JOIN trace_events e ON e.tenant_id = r.tenant_id AND e.run_id = r.id
WHERE {_cohort("r")} AND e.kind = 'node' AND e.agent = 'supervisor' AND e.name = 'routing'
GROUP BY 1"""  # noqa: S608

AGENTS = f"""
SELECT e.name, count(DISTINCT r.id) FROM agent_runs r
JOIN trace_events e ON e.tenant_id = r.tenant_id AND e.run_id = r.id
WHERE {_cohort("r")} AND e.kind = 'node'
AND e.name IN ('knowledge', 'transaction', 'escalation', 'single')
GROUP BY e.name"""  # noqa: S608


@router.get("")
async def analytics(
    db: DB, principal: Viewer, window: Annotated[Window, Query()] = "7d"
) -> Analytics:
    now = datetime.now(UTC)
    span = SPANS[window]
    since = now - span if span else None
    params = {"t": principal.tenant_id, "since": since}

    async def rows(sql: str) -> list[Any]:
        return list((await db.execute(text(sql), params)).all())

    async def counts(sql: str) -> dict[str, int]:
        return {str(k): int(v) for k, v in await rows(sql) if k is not None}

    found = await rows(CONVERSATIONS)
    active = [r for r in found if r.active]
    by_status: dict[str, int] = {}
    per_day: dict[str, int] = {}
    for r in active:
        by_status[r.status] = by_status.get(r.status, 0) + 1
        per_day[r.day] = per_day.get(r.day, 0) + 1
    resolved = [r for r in active if r.status == "resolved"]
    conversations = ConversationStats(
        started=len(found),
        with_customer_message=len(active),
        empty=len(found) - len(active),
        owned_by_ai=sum(r.owner_type == "ai" and r.status != "resolved" for r in active),
        owned_by_human=sum(r.owner_type == "human" and r.status != "resolved" for r in active),
        by_status=by_status,
        handoff=ratio(sum(r.handed_off for r in active), len(active)),
        resolved=ratio(len(resolved), len(active)),
        resolved_without_a_person=ratio(
            sum(not r.handed_off and not r.person_replied for r in resolved), len(active)
        ),
        per_day=sorted(per_day.items()),
    )

    states = await counts(ACTIONS)
    succeeded, failed = states.get("succeeded", 0), states.get("failed", 0)
    total = sum(states.values())
    rejected = states.get("rejected", 0)
    actions = ActionStats(
        created=total,
        by_state=states,
        completion=ratio(succeeded, succeeded + failed),
        failure=ratio(failed, succeeded + failed),
        not_performed=rejected,
        open=total - succeeded - failed - rejected,
    )

    tally = {"approved": 0, "rejected_by_staff": 0, "closed_without_decision": 0, "waiting": 0}
    asked = await rows(APPROVALS)
    for r in asked:
        if r.to_state is None:
            tally["waiting"] += 1
        elif r.to_state == "rejected" and r.actor_type == "user":
            tally["rejected_by_staff"] += 1
        elif r.to_state == "rejected":
            tally["closed_without_decision"] += 1
        else:
            tally["approved"] += 1
    approvals = ApprovalStats(requested=len(asked), **tally)

    unknown = await counts(RECOVERY)
    ever = sum(unknown.values())
    done, lost = unknown.get("succeeded", 0), unknown.get("failed", 0)
    still = unknown.get("unknown_outcome", 0)
    recovery = RecoveryStats(
        ever_unknown=ever, now_succeeded=done, now_failed=lost, still_unknown=still,
        other=ever - done - lost - still, recovered=ratio(done + lost, ever),
    )  # fmt: skip

    statuses: dict[str, int] = {}
    outcomes: dict[str, int] = {}
    for status, outcome, number in await rows(TURNS):
        statuses[status] = statuses.get(status, 0) + number
        if outcome:
            outcomes[outcome] = outcomes.get(outcome, 0) + number
    models = [
        ModelGroup(
            provider=r.provider,
            model=r.model,
            mode=r.mode,
            simulated=r.simulated,
            turns=r.turns,
            model_calls=r.model_calls,
            turns_with_token_usage=r.with_usage,
            tokens_in=r.tokens_in,
            tokens_out=r.tokens_out,
            latency_samples=r.samples,
            latency_p50_ms=r.p50 if r.samples >= P50_MIN_SAMPLES else None,
            latency_p95_ms=r.p95 if r.samples >= P95_MIN_SAMPLES else None,
        )  # fmt: skip
        for r in await rows(MODELS)
    ]
    turns = TurnStats(
        turns=sum(statuses.values()),
        by_status=statuses,
        by_outcome=outcomes,
        intents=await counts(INTENTS),
        agents=await counts(AGENTS),
        models=models,
    )
    return Analytics(
        window=window, since=since, generated_at=now, conversations=conversations,
        actions=actions, approvals=approvals, recovery=recovery, turns=turns,
    )  # fmt: skip


class EvaluationOut(Out):
    id: str
    simulated: bool
    provider: str
    model: str
    started_at: datetime
    config: dict[str, Any]
    summary: dict[str, Any]


@router.get("/evaluations")
async def evaluations(db: DB, principal: Viewer) -> list[EvaluationOut]:
    """Published harness runs. These are test results, not customer activity."""
    result = await db.execute(
        text(
            "SELECT id::text AS id, simulated, provider, model, started_at, config, summary "
            "FROM eval_runs WHERE tenant_id = :t ORDER BY started_at DESC LIMIT 10"
        ),
        {"t": principal.tenant_id},
    )
    return [EvaluationOut(**row._mapping) for row in result]
