from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class KnowledgeSettings(BaseSettings):
    """Shared by the API (query embedding, upload limits) and the worker (indexing)."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    # "hash" is a deterministic stand-in for tests and offline CI. It is NOT semantic.
    embedding_provider: Literal["fastembed", "hash"] = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"  # must output 384 dimensions
    fastembed_cache_dir: str | None = None
    max_upload_bytes: int = 5 * 1024 * 1024
    # Evidence gate. Unset = per-provider default (see modules/knowledge/retrieval.py).
    evidence_min_similarity: float | None = None
    evidence_min_coverage: float = 0.75

    def assert_embedder_allowed(self) -> None:
        """Called at API and worker start-up, and whenever an embedder is created."""
        if self.env == "production" and self.embedding_provider == "hash":
            raise ValueError("EMBEDDING_PROVIDER=hash is refused when ENV=production")


class WorkerSettings(KnowledgeSettings):
    """The worker receives no auth secrets and no API or owner database URL."""

    worker_database_url: str
    worker_poll_seconds: float = 1.0
    job_lease_seconds: int = 60
    job_timeout_seconds: int = 600
    # Checkpoint retention: finished turns and actions are purged after this long; dead
    # unfinished turns are abandoned (and then purged) after the second window.
    checkpoint_retention_hours: int = 24
    checkpoint_stale_hours: int = 168
    purge_interval_seconds: int = 600
    parse_timeout_seconds: int = 60


class CrawlLimits(KnowledgeSettings):
    """Website ingestion settings, shared by the API (job creation) and the crawl runner."""

    crawler_rpc_url: str = ""  # the isolated crawler (empty = website ingestion unavailable)
    crawl_max_pages: int = 50  # per job (the database allows at most 100)
    crawl_max_depth: int = 2
    crawl_delay_seconds: float = 1.0  # between requests to one site (robots Crawl-delay wins)
    crawl_max_active_jobs: int = 2  # per organization
    crawl_jobs_per_day: int = 20  # per organization
    crawl_lease_seconds: int = 120
    # TEST/FIXTURE ONLY: host names allowed despite failing the public-name rules. Refused in
    # production (validator below).
    crawl_test_hosts: str = ""

    @model_validator(mode="after")
    def _no_test_hosts_in_production(self) -> "CrawlLimits":
        if self.env == "production" and self.crawl_test_hosts:
            raise ValueError("CRAWL_TEST_HOSTS is refused when ENV=production")
        return self


class VoiceLimits(BaseSettings):
    """Phase 8C. The speech service is internal; empty URL = voice unavailable everywhere."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    speech_rpc_url: str = ""
    voice_stt_per_session_per_minute: int = 6
    voice_stt_per_tenant_per_minute: int = 60
    voice_tts_per_session_per_minute: int = 12
    voice_tts_per_tenant_per_minute: int = 120
    voice_tenant_concurrent: int = 4


class CrawlSettings(CrawlLimits):
    """The crawl runner: its own least-privilege role (escalyn_crawl, migration 0009), the
    password read from a Docker secret file. No auth, provider or other database secrets."""

    crawl_database_url: str  # without a password, e.g. postgresql+asyncpg://escalyn_crawl@db/x
    crawl_db_password_file: str = "/run/secrets/crawl_db_password"  # noqa: S105 (a path)

    def runner_database_url(self) -> str:
        from pathlib import Path

        from sqlalchemy.engine import make_url

        password = Path(self.crawl_db_password_file).read_text().strip()
        return (
            make_url(self.crawl_database_url)
            .set(password=password)
            .render_as_string(hide_password=False)
        )


class Settings(CrawlLimits, VoiceLimits):
    # Restricted app role. Row-level security only protects us if the API never uses the owner role.
    database_url: str
    auth_mode: Literal["dev", "clerk"] = "dev"
    dev_auth_secret: SecretStr = SecretStr("")
    customer_token_secret: SecretStr
    clerk_issuer: str = ""
    clerk_jwks_url: str = ""
    clerk_authorized_parties: str = ""  # comma-separated web origins
    cors_origins: str = "http://localhost:3000"
    staff_token_ttl_seconds: int = 8 * 3600
    customer_token_ttl_seconds: int = 24 * 3600

    # ---- Phase 3: agents. "mock" is a deterministic rule-based stand-in, NOT a language model.
    llm_provider: Literal["mock", "groq"] = "mock"
    llm_model: str = ""  # required for real providers; no model id is hardcoded
    llm_model_supervisor: str = ""  # optional per-role overrides
    llm_model_knowledge: str = ""
    llm_model_verifier: str = ""
    llm_model_transaction: str = ""
    llm_model_escalation: str = ""
    llm_model_single: str = ""
    groq_api_key: SecretStr = SecretStr("")
    groq_base_url: str = "https://api.groq.com/openai/v1"
    llm_reasoning_effort: Literal["", "low", "medium", "high"] = "low"
    llm_max_output_tokens: int = 1500
    llm_timeout_seconds: float = 20
    llm_max_retries: int = 2
    llm_retry_backoff_seconds: float = 1.0
    agent_mode: Literal["multi", "single"] = "multi"  # "single" = evaluation baseline
    agent_max_hops: int = 6
    agent_max_tool_calls: int = 8
    agent_max_llm_calls: int = 10
    agent_max_tokens: int = 12_000
    agent_turn_deadline_seconds: float = 45
    agent_tool_timeout_seconds: float = 8
    agent_run_lease_seconds: int = 90
    agent_max_attempts: int = 3  # first execution + resumes

    # ---- Phase 4: sandbox commerce (SANDBOX: fake data, no real transactions) ----------
    commerce_base_url: str = ""  # empty = business integration unavailable
    sandbox_service_secret: SecretStr = SecretStr("")
    commerce_timeout_seconds: float = 3
    commerce_connect_timeout_seconds: float = 2
    # ---- business policy: enforced by code, never by a model or a document -------------
    refund_approval_threshold_cents: int = 10_000  # above this a manager must approve
    refund_max_cents: int = 100_000  # above this the platform never executes
    refund_damage_window_days: int = 7  # must not exceed the commerce system's own limit
    confirmation_ttl_seconds: int = 30 * 60
    approval_ttl_seconds: int = 2 * 3600
    action_rate_limit_per_hour: int = 5  # proposals per customer per action type
    action_max_sends: int = 3  # first attempt + staff-authorized retries
    action_exec_lease_seconds: int = 60
    # ---- customer verification (sandbox one-time code) ---------------------------------
    verification_code_ttl_seconds: int = 10 * 60
    verification_session_ttl_seconds: int = 4 * 3600
    verification_max_attempts: int = 5  # guesses per code
    verification_starts_per_session: int = 3  # per 10 minutes
    verification_starts_per_email: int = 5  # per hour, across sessions
    verification_starts_per_tenant: int = 100  # per hour
    # ---- model quota protection --------------------------------------------------------
    rate_turns_per_session_per_minute: int = 12
    rate_turns_per_tenant_per_minute: int = 30
    rate_turns_per_tenant_per_day: int = 200
    rate_sessions_per_tenant_per_hour: int = 300
    # ---- Phase 5: customer and operator experience --------------------------------------
    rate_messages_per_session_per_minute: int = 30  # also while a person owns the chat
    rate_conversations_per_session_per_hour: int = 30
    rate_copilot_per_tenant_per_hour: int = 60
    sse_poll_seconds: float = 0.7  # how often an open stream checks for committed events
    sse_heartbeat_seconds: float = 10
    sse_max_seconds: float = 300  # the client then reconnects with its cursor
    sse_max_streams_per_principal: int = 6
    sse_max_streams_total: int = 200
    # ---- Phase 8A: scoped credentials for the local MCP server ---------------------------
    mcp_rate_limit_per_minute: int = 60  # requests per credential, counted in the database
    mcp_credential_default_hours: int = 8
    mcp_credential_max_hours: int = 720  # 30 days
    mcp_max_active_per_user: int = 5

    @model_validator(mode="after")
    def _validate(self) -> "Settings":
        if len(self.customer_token_secret.get_secret_value()) < 32:
            raise ValueError("CUSTOMER_TOKEN_SECRET must be at least 32 characters")
        if self.auth_mode == "dev":
            if self.env == "production":
                raise ValueError("AUTH_MODE=dev is refused when ENV=production")
            if len(self.dev_auth_secret.get_secret_value()) < 32:
                raise ValueError("DEV_AUTH_SECRET must be at least 32 characters")
        elif not (self.clerk_issuer and self.clerk_jwks_url and self.clerk_authorized_parties):
            raise ValueError(
                "Clerk mode needs CLERK_ISSUER, CLERK_JWKS_URL, CLERK_AUTHORIZED_PARTIES"
            )
        if (
            self.env == "production"
            and "change-me" in self.customer_token_secret.get_secret_value()
        ):
            raise ValueError("Placeholder secret refused in production")
        if self.llm_provider == "groq" and not (
            self.groq_api_key.get_secret_value() and self.llm_model
        ):
            raise ValueError("LLM_PROVIDER=groq needs GROQ_API_KEY and LLM_MODEL")
        # A live turn must never lose its lease, or a second worker could take it over.
        if self.agent_run_lease_seconds < self.agent_turn_deadline_seconds + 30:
            raise ValueError("AGENT_RUN_LEASE_SECONDS must exceed the turn deadline by 30s")
        if self.commerce_base_url and len(self.sandbox_service_secret.get_secret_value()) < 32:
            raise ValueError("SANDBOX_SERVICE_SECRET must be at least 32 characters")
        if self.env == "production" and self.commerce_base_url:
            raise ValueError("The SANDBOX commerce integration is refused when ENV=production")
        # An executing action must not look dead while its HTTP calls can still be running.
        if self.action_exec_lease_seconds < 5 * self.commerce_timeout_seconds:
            raise ValueError("ACTION_EXEC_LEASE_SECONDS must be at least 5x the commerce timeout")
        return self

    def assert_llm_allowed(self) -> None:
        if self.env == "production" and self.llm_provider == "mock":
            raise ValueError("LLM_PROVIDER=mock is refused when ENV=production")

    def model_for(self, role: str) -> str:
        return str(getattr(self, f"llm_model_{role}", "") or self.llm_model)


@lru_cache
def get_settings() -> Settings:
    return Settings()
