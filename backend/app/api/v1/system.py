"""Read-only views of how this deployment is configured and how its integrations are doing.

Both endpoints are for admins and managers, and both are built from an explicit allow-list:
no secret, credential, database address or internal URL is ever returned. Configuration comes
from deployment environment variables and is the same for every organization; nothing here can
be edited through the API. Activity figures are read from this organization's own records
(row-level security applies as for every staff request).
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text

from app.api.v1.schemas import Out
from app.auth.deps import DB, Config, Principal, require_role
from app.config import Settings
from app.modules.integrations.commerce import Health
from app.modules.knowledge.embeddings import FastEmbedder, HashEmbedder

router = APIRouter(tags=["system"])
Viewer = Annotated[Principal, Depends(require_role("admin", "manager"))]
ROLES = ("supervisor", "knowledge", "verifier", "transaction", "escalation", "single")
WINDOW = timedelta(hours=24)


class CommerceStatus(Out):
    kind: str
    configured: bool
    health: Health
    checked_at: datetime
    request_timeout_seconds: float
    connect_timeout_seconds: float
    failure_injection_available: bool
    actions_24h: dict[str, int]  # action state -> count, created in the last 24 hours
    lookups_24h: dict[str, int]  # business status of read/write tool calls -> count


class ModelStatus(Out):
    provider: str
    simulated: bool
    default_model: str
    role_models: dict[str, str]
    credential_configured: bool
    live_check: bool  # always False: a live call would spend the provider's quota
    calls_24h: list[dict[str, Any]]  # provider, simulated, status, calls
    last_call_at: datetime | None


class EmbeddingStatus(Out):
    provider: str
    model: str
    semantic: bool
    indexed_documents: int
    chunks: int
    index_models: dict[str, int]  # embedding model recorded on the chunks -> count
    index_matches_config: bool | None  # None: nothing indexed yet


class Integrations(Out):
    generated_at: datetime
    commerce: CommerceStatus
    model: ModelStatus
    embeddings: EmbeddingStatus


def expected_index_model(settings: Settings) -> str:
    return HashEmbedder.name if settings.embedding_provider == "hash" else settings.embedding_model


def evidence_threshold(settings: Settings) -> tuple[float, str]:
    if settings.evidence_min_similarity is not None:
        return settings.evidence_min_similarity, "configured"
    default = (
        HashEmbedder if settings.embedding_provider == "hash" else FastEmbedder
    ).min_similarity
    return default, "default for the embedding provider"


async def _counts(db: DB, sql: str, **params: Any) -> dict[str, int]:
    rows = (await db.execute(text(sql), params)).all()
    return {str(key): int(count) for key, count in rows}


@router.get("/integrations")
async def integrations(
    request: Request, db: DB, principal: Viewer, settings: Config
) -> Integrations:
    now = datetime.now(UTC)
    since = now - WINDOW
    t = principal.tenant_id
    health = await request.app.state.runtime.commerce.health()
    actions = await _counts(
        db,
        "SELECT state, count(*) FROM actions WHERE tenant_id = :t AND created_at >= :since "
        "GROUP BY state",
        t=t, since=since,
    )  # fmt: skip
    lookups = await _counts(
        db,
        "SELECT attrs->>'business_status', count(*) FROM trace_events "
        "WHERE tenant_id = :t AND kind = 'tool' AND name <> 'search_knowledge' "
        "AND attrs ? 'business_status' AND started_at >= :since GROUP BY 1",
        t=t, since=since,
    )  # fmt: skip
    calls = (
        await db.execute(
            text(
                "SELECT attrs->>'provider' AS provider, "
                "(attrs->>'simulated')::boolean AS simulated, status, count(*) AS calls "
                "FROM trace_events WHERE tenant_id = :t "
                "AND kind = 'llm' AND started_at >= :since GROUP BY 1, 2, 3 ORDER BY 4 DESC, 3"
            ),
            {"t": t, "since": since},
        )
    ).all()
    last_call = await db.scalar(
        text("SELECT max(started_at) FROM trace_events WHERE tenant_id = :t AND kind = 'llm'"),
        {"t": t},
    )
    documents = await db.scalar(
        text(
            "SELECT count(*) FROM documents d JOIN document_versions v "
            "ON v.id = d.current_version_id AND v.tenant_id = d.tenant_id "
            "WHERE d.tenant_id = :t AND d.deleted_at IS NULL AND v.status = 'ready'"
        ),
        {"t": t},
    )
    index_models = await _counts(
        db,
        "SELECT embedding_model, count(*) FROM chunks WHERE tenant_id = :t GROUP BY 1",
        t=t,
    )
    expected = expected_index_model(settings)
    return Integrations(
        generated_at=now,
        commerce=CommerceStatus(
            kind="sandbox_commerce",
            configured=bool(settings.commerce_base_url),
            health=health,
            checked_at=now,
            request_timeout_seconds=settings.commerce_timeout_seconds,
            connect_timeout_seconds=settings.commerce_connect_timeout_seconds,
            failure_injection_available=settings.env != "production",
            actions_24h=actions,
            lookups_24h=lookups,
        ),
        model=ModelStatus(
            provider=settings.llm_provider,
            simulated=settings.llm_provider == "mock",
            default_model=settings.llm_model or settings.llm_provider,
            role_models={r: settings.model_for(r) or settings.llm_provider for r in ROLES},
            credential_configured=(
                bool(settings.groq_api_key.get_secret_value())
                if settings.llm_provider == "groq"
                else False
            ),
            live_check=False,
            calls_24h=[dict(r._mapping) for r in calls],
            last_call_at=last_call,
        ),
        embeddings=EmbeddingStatus(
            provider=settings.embedding_provider,
            model=expected,
            semantic=settings.embedding_provider != "hash",
            indexed_documents=int(documents or 0),
            chunks=sum(index_models.values()),
            index_models=index_models,
            index_matches_config=(set(index_models) == {expected}) if index_models else None,
        ),
    )


class Setting(Out):
    key: str  # the environment variable that sets it
    label: str
    value: str | int | float | bool
    unit: str | None = None


class SettingsGroup(Out):
    id: str
    title: str
    description: str
    items: list[Setting]


class AgentSettings(Out):
    source: str
    editable: bool
    groups: list[SettingsGroup]


def _item(key: str, label: str, value: Any, unit: str | None = None) -> Setting:
    return Setting(key=key.upper(), label=label, value=value, unit=unit)


def agent_settings_groups(s: Settings) -> list[SettingsGroup]:
    """An explicit allow-list. Adding a field here is a deliberate decision: never add a
    secret, a credential, a database URL or a service address."""
    threshold, threshold_source = evidence_threshold(s)
    models = [
        _item(f"llm_model_{r}", f"Model for {r}", s.model_for(r) or s.llm_provider) for r in ROLES
    ]
    return [
        SettingsGroup(
            id="runtime",
            title="Agent runtime",
            description="Which design answers customers and which model each agent uses.",
            items=[
                _item("agent_mode", "Agent design", s.agent_mode),
                _item("llm_provider", "Model provider", s.llm_provider),
                _item("llm_model", "Default model", s.llm_model or s.llm_provider),
                *models,
                _item("llm_reasoning_effort", "Reasoning effort", s.llm_reasoning_effort or "none"),
                _item(
                    "llm_max_output_tokens",
                    "Max output per call",
                    s.llm_max_output_tokens,
                    "tokens",
                ),
                _item("llm_timeout_seconds", "Model call timeout", s.llm_timeout_seconds, "s"),
                _item("llm_max_retries", "Retries on transient errors", s.llm_max_retries),
            ],
        ),  # fmt: skip
        SettingsGroup(
            id="budgets",
            title="Per-turn budgets",
            description="Hard limits on one customer turn. Exceeding one hands off to a person.",
            items=[
                _item("agent_max_hops", "Agent hops", s.agent_max_hops),
                _item("agent_max_tool_calls", "Tool calls", s.agent_max_tool_calls),
                _item("agent_max_llm_calls", "Model calls", s.agent_max_llm_calls),
                _item("agent_max_tokens", "Tokens", s.agent_max_tokens, "tokens"),
                _item(
                    "agent_turn_deadline_seconds",
                    "Turn deadline",
                    s.agent_turn_deadline_seconds,
                    "s",
                ),
                _item(
                    "agent_tool_timeout_seconds", "Tool timeout", s.agent_tool_timeout_seconds, "s"
                ),
            ],
        ),  # fmt: skip
        SettingsGroup(
            id="retrieval",
            title="Knowledge retrieval",
            description="How passages are found and when the assistant must abstain.",
            items=[
                _item("embedding_provider", "Embedding provider", s.embedding_provider),
                _item("embedding_model", "Embedding model", expected_index_model(s)),
                _item(
                    "evidence_min_similarity", f"Evidence threshold ({threshold_source})", threshold
                ),
                _item("evidence_min_coverage", "Minimum query coverage", s.evidence_min_coverage),
            ],
        ),  # fmt: skip
        SettingsGroup(
            id="policy",
            title="Business policy (enforced by code)",
            description="Limits the policy engine applies to every action. No model or "
            "document can change them.",
            items=[
                _item(
                    "refund_approval_threshold_cents",
                    "Manager approval above",
                    s.refund_approval_threshold_cents,
                    "cents",
                ),
                _item("refund_max_cents", "Platform refund limit", s.refund_max_cents, "cents"),
                _item(
                    "refund_damage_window_days",
                    "Damage report window",
                    s.refund_damage_window_days,
                    "days",
                ),
                _item(
                    "confirmation_ttl_seconds",
                    "Customer confirmation expires after",
                    s.confirmation_ttl_seconds,
                    "s",
                ),
                _item(
                    "approval_ttl_seconds",
                    "Manager approval expires after",
                    s.approval_ttl_seconds,
                    "s",
                ),
                _item(
                    "action_rate_limit_per_hour",
                    "Proposals per customer per type",
                    s.action_rate_limit_per_hour,
                    "per hour",
                ),
                _item("action_max_sends", "Sends per action (first + retries)", s.action_max_sends),
            ],
        ),  # fmt: skip
        SettingsGroup(
            id="verification",
            title="Customer verification",
            description="One-time code before any account data or action.",
            items=[
                _item(
                    "verification_code_ttl_seconds",
                    "Code valid for",
                    s.verification_code_ttl_seconds,
                    "s",
                ),
                _item(
                    "verification_session_ttl_seconds",
                    "Verification lasts",
                    s.verification_session_ttl_seconds,
                    "s",
                ),
                _item("verification_max_attempts", "Guesses per code", s.verification_max_attempts),
                _item(
                    "verification_starts_per_email",
                    "Codes per email",
                    s.verification_starts_per_email,
                    "per hour",
                ),
                _item(
                    "verification_starts_per_session",
                    "Codes per session",
                    s.verification_starts_per_session,
                    "per 10 min",
                ),
                _item(
                    "verification_starts_per_tenant",
                    "Codes per organization",
                    s.verification_starts_per_tenant,
                    "per hour",
                ),
            ],
        ),  # fmt: skip
        SettingsGroup(
            id="limits",
            title="Rate limits",
            description="Protect the model quota and the service from overuse.",
            items=[
                _item(
                    "rate_turns_per_session_per_minute",
                    "AI turns per chat",
                    s.rate_turns_per_session_per_minute,
                    "per minute",
                ),
                _item(
                    "rate_turns_per_tenant_per_minute",
                    "AI turns per organization",
                    s.rate_turns_per_tenant_per_minute,
                    "per minute",
                ),
                _item(
                    "rate_turns_per_tenant_per_day",
                    "AI turns per organization",
                    s.rate_turns_per_tenant_per_day,
                    "per day",
                ),
                _item(
                    "rate_messages_per_session_per_minute",
                    "Messages per chat",
                    s.rate_messages_per_session_per_minute,
                    "per minute",
                ),
                _item(
                    "rate_sessions_per_tenant_per_hour",
                    "New chat sessions",
                    s.rate_sessions_per_tenant_per_hour,
                    "per hour",
                ),
                _item(
                    "rate_copilot_per_tenant_per_hour",
                    "Copilot suggestions",
                    s.rate_copilot_per_tenant_per_hour,
                    "per hour",
                ),
            ],
        ),  # fmt: skip
    ]


@router.get("/agent-settings")
async def agent_settings(principal: Viewer, settings: Config) -> AgentSettings:
    return AgentSettings(
        source="Deployment environment variables. The same for every organization on this "
        "deployment; changing one requires a redeploy.",
        editable=False,
        groups=agent_settings_groups(settings),
    )
