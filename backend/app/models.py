"""ORM mappings. The schema itself (constraints, RLS, grants) lives in Alembic migrations."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    DateTime,
    FetchedValue,
    ForeignKey,
    Identity,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict[str, Any]: JSONB}


def pk() -> Mapped[UUID]:
    return mapped_column(primary_key=True, default=uuid4)


def created() -> Mapped[datetime]:
    return mapped_column(server_default=FetchedValue())


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[UUID] = pk()
    name: Mapped[str]
    slug: Mapped[str]
    clerk_org_id: Mapped[str | None]
    widget_public_key: Mapped[str]
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = created()


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = pk()
    clerk_user_id: Mapped[str | None]
    email: Mapped[str]
    name: Mapped[str]
    created_at: Mapped[datetime] = created()


class Membership(Base):
    __tablename__ = "memberships"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = created()


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    external_ref: Mapped[str]
    email: Mapped[str]
    name: Mapped[str]
    verified_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()


class CustomerSession(Base):
    __tablename__ = "customer_sessions"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    customer_id: Mapped[UUID | None]
    token_hash: Mapped[str]
    verified: Mapped[bool] = mapped_column(default=False)
    verified_until: Mapped[datetime | None]
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    session_id: Mapped[UUID]
    customer_id: Mapped[UUID | None]
    status: Mapped[str] = mapped_column(default="open")
    owner_type: Mapped[str] = mapped_column(default="ai")
    owner_user_id: Mapped[UUID | None]
    priority: Mapped[str] = mapped_column(default="normal")
    version: Mapped[int] = mapped_column(default=0)
    ownership_epoch: Mapped[int] = mapped_column(default=0)
    last_message_at: Mapped[datetime] = created()
    created_at: Mapped[datetime] = created()


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    role: Mapped[str]
    author_user_id: Mapped[UUID | None]
    content: Mapped[str]
    citations: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    turn_id: Mapped[UUID | None]
    sensitive: Mapped[bool] = mapped_column(default=False)  # holds verified account data
    action_id: Mapped[UUID | None]
    action_event: Mapped[str | None]
    client_id: Mapped[UUID | None]  # chosen by the sender: makes a retried send harmless
    created_at: Mapped[datetime] = created()


class AuditLog(Base):
    __tablename__ = "audit_log"
    # No RETURNING on insert: the worker role may append audit rows but not read them.
    __mapper_args__ = {"eager_defaults": False}
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    actor_type: Mapped[str]
    actor_id: Mapped[str]
    action: Mapped[str]
    target: Mapped[str]
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = created()


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    title: Mapped[str]
    source_type: Mapped[str]
    visibility: Mapped[str] = mapped_column(default="internal")
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    current_version_id: Mapped[UUID | None]
    created_by: Mapped[UUID | None]
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()
    deleted_at: Mapped[datetime | None]
    source_url: Mapped[str | None] = mapped_column(default=None)  # website pages (Phase 8B)


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    document_id: Mapped[UUID]
    version: Mapped[int]
    content_hash: Mapped[str]
    filename: Mapped[str]
    byte_size: Mapped[int]
    # Deferred: listing versions must not load megabytes of file bytes.
    content: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    status: Mapped[str] = mapped_column(default="queued")
    error: Mapped[str | None]
    chunk_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = created()
    indexed_at: Mapped[datetime | None]


class Chunk(Base):
    """The generated `tsv` column is database-only and deliberately not mapped."""

    __tablename__ = "chunks"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    document_id: Mapped[UUID]
    version_id: Mapped[UUID]
    version_number: Mapped[int]
    visibility: Mapped[str]
    ordinal: Mapped[int]
    heading: Mapped[str]
    section_path: Mapped[str]
    content: Mapped[str]
    token_count: Mapped[int]
    # Attribute is `meta` because SQLAlchemy reserves `metadata`.
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict)
    embedding: Mapped[Any] = mapped_column(Vector(384))
    embedding_model: Mapped[str]


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(default="ingest")
    document_id: Mapped[UUID]
    version_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    run_after: Mapped[datetime] = created()
    locked_at: Mapped[datetime | None]
    locked_by: Mapped[str | None]
    last_error: Mapped[str | None]
    created_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None]


class AgentRun(Base):
    __tablename__ = "agent_runs"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    turn_id: Mapped[UUID]
    input_message_id: Mapped[UUID]
    session_id: Mapped[UUID | None]  # the customer session that sent the message
    mode: Mapped[str]
    provider: Mapped[str]
    model: Mapped[str]
    simulated: Mapped[bool]
    status: Mapped[str] = mapped_column(default="running")
    outcome: Mapped[str | None]
    expected_version: Mapped[int]
    lease_owner: Mapped[str | None]
    lease_expires_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(default=1)
    hops: Mapped[int] = mapped_column(default=0)
    llm_calls: Mapped[int] = mapped_column(default=0)
    tool_calls: Mapped[int] = mapped_column(default=0)
    tokens_in: Mapped[int | None]
    tokens_out: Mapped[int | None]
    latency_ms: Mapped[int | None]
    error_code: Mapped[str | None]
    created_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None]


class TraceEvent(Base):
    __tablename__ = "trace_events"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[UUID]
    run_id: Mapped[UUID]
    kind: Mapped[str]
    agent: Mapped[str]
    name: Mapped[str]
    status: Mapped[str]
    started_at: Mapped[datetime]
    duration_ms: Mapped[int]
    tokens_in: Mapped[int | None]
    tokens_out: Mapped[int | None]
    attrs: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Handoff(Base):
    __tablename__ = "handoffs"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    run_id: Mapped[UUID | None]
    action_id: Mapped[UUID | None]
    summary: Mapped[dict[str, Any]]
    reason: Mapped[str]
    category: Mapped[str]
    priority: Mapped[str]
    accepted_by: Mapped[UUID | None]
    accepted_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()


class OperatorSuggestion(Base):
    __tablename__ = "operator_suggestions"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    run_id: Mapped[UUID]
    content: Mapped[str]
    citations: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    suppressed_reason: Mapped[str]
    used: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = created()


class VerificationChallenge(Base):
    __tablename__ = "verification_challenges"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    session_id: Mapped[UUID]
    email_hash: Mapped[str]
    customer_ref: Mapped[str | None]  # null = no such customer; behaves the same outwardly
    customer_name: Mapped[str | None]
    customer_email: Mapped[str | None]
    code_hash: Mapped[str]
    expires_at: Mapped[datetime]
    attempts: Mapped[int] = mapped_column(default=0)
    consumed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()


class Action(Base):
    """One intended business mutation. See modules/actions/states.py for the lifecycle."""

    __tablename__ = "actions"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    session_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    run_id: Mapped[UUID]
    turn_id: Mapped[UUID]
    type: Mapped[str]
    resource_id: Mapped[str]
    params: Mapped[dict[str, Any]]
    params_hash: Mapped[str]
    idempotency_key: Mapped[str]
    state: Mapped[str] = mapped_column(default="proposed")
    requires_confirmation: Mapped[bool]
    requires_approval: Mapped[bool]
    ownership_epoch: Mapped[int]
    confirmed_at: Mapped[datetime | None]
    confirmed_params_hash: Mapped[str | None]
    approved_by: Mapped[UUID | None]
    approved_at: Mapped[datetime | None]
    approved_params_hash: Mapped[str | None]
    retry_authorized_by: Mapped[UUID | None]
    retry_epoch: Mapped[int | None]
    send_count: Mapped[int] = mapped_column(default=0)
    exec_token: Mapped[str | None]
    exec_lease_expires_at: Mapped[datetime | None]
    result: Mapped[dict[str, Any] | None]
    error_code: Mapped[str | None]
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()


class ActionTransition(Base):
    __tablename__ = "action_transitions"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[UUID]
    action_id: Mapped[UUID]
    from_state: Mapped[str | None]
    to_state: Mapped[str]
    actor_type: Mapped[str]
    actor_id: Mapped[str]
    reason: Mapped[str | None]
    created_at: Mapped[datetime] = created()


class PolicyDecision(Base):
    __tablename__ = "policy_decisions"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    run_id: Mapped[UUID | None]
    action_id: Mapped[UUID | None]
    stage: Mapped[str]
    operation: Mapped[str]
    check_name: Mapped[str]
    passed: Mapped[bool]
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = created()


class ConversationEvent(Base):
    """Written only by database triggers. Identifiers only, never content."""

    __tablename__ = "conversation_events"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    type: Mapped[str]
    audience: Mapped[str]
    ref: Mapped[UUID | None]
    tenant_seq: Mapped[int | None] = mapped_column(BigInteger)
    customer_seq: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = created()


class ConversationNote(Base):
    """Internal. Row-level security hides it from every non-staff context."""

    __tablename__ = "conversation_notes"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    author_user_id: Mapped[UUID]
    content: Mapped[str]
    created_at: Mapped[datetime] = created()


class ConversationRead(Base):
    __tablename__ = "conversation_reads"
    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    conversation_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    last_read_at: Mapped[datetime]


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    kind: Mapped[str]
    action_id: Mapped[UUID | None]
    recipient_user_id: Mapped[UUID | None]
    managers_only: Mapped[bool] = mapped_column(default=False)
    dedupe_key: Mapped[str]
    created_at: Mapped[datetime] = created()


class NotificationRead(Base):
    __tablename__ = "notification_reads"
    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    notification_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    read_at: Mapped[datetime] = created()


class CopilotDraft(Base):
    __tablename__ = "copilot_drafts"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    created_by: Mapped[UUID]
    conversation_version: Mapped[int]
    result: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = created()


class EvalRun(Base):
    """A published evaluation summary. Kept apart from operational activity."""

    __tablename__ = "eval_runs"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    simulated: Mapped[bool]
    provider: Mapped[str]
    model: Mapped[str]
    started_at: Mapped[datetime]
    config: Mapped[dict[str, Any]]
    summary: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = created()


class McpCredential(Base):
    """A scoped credential for the local MCP server (Phase 8A). The secret is never stored."""

    __tablename__ = "mcp_credentials"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    user_id: Mapped[UUID]
    name: Mapped[str]
    profile: Mapped[str]
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String))
    secret_hash: Mapped[str]
    display_prefix: Mapped[str]
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    revoked_by: Mapped[UUID | None]
    last_used_at: Mapped[datetime | None]
    window_started_at: Mapped[datetime | None]
    window_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = created()


class CrawlJob(Base):
    """A website ingestion job (Phase 8B)."""

    __tablename__ = "crawl_jobs"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    created_by: Mapped[UUID | None]
    mode: Mapped[str]
    start_url: Mapped[str]
    allowed_host: Mapped[str]
    max_pages: Mapped[int]
    max_depth: Mapped[int]
    status: Mapped[str] = mapped_column(default="queued")
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    pages_discovered: Mapped[int] = mapped_column(default=0)
    pages_fetched: Mapped[int] = mapped_column(default=0)
    pages_new: Mapped[int] = mapped_column(default=0)
    pages_updated: Mapped[int] = mapped_column(default=0)
    pages_unchanged: Mapped[int] = mapped_column(default=0)
    pages_skipped: Mapped[int] = mapped_column(default=0)
    pages_failed: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    lease_owner: Mapped[str | None]
    lease_expires_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = created()


class CrawlJobPage(Base):
    __tablename__ = "crawl_job_pages"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    job_id: Mapped[UUID]
    url: Mapped[str]
    depth: Mapped[int]
    status: Mapped[str] = mapped_column(default="queued")
    outcome: Mapped[str | None]
    reason: Mapped[str | None]
    web_page_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(server_default=FetchedValue())
    updated_at: Mapped[datetime] = created()


class WebPage(Base):
    """Provenance and review state of one crawled URL (unique per tenant)."""

    __tablename__ = "web_pages"
    id: Mapped[UUID] = pk()
    tenant_id: Mapped[UUID]
    url: Mapped[str]
    host: Mapped[str]
    title: Mapped[str] = mapped_column(default="")
    content_hash: Mapped[str | None]
    etag: Mapped[str | None]
    last_modified: Mapped[str | None]
    http_status: Mapped[int | None]
    retrieved_at: Mapped[datetime | None]
    extracted_text: Mapped[str] = mapped_column(default="")
    injection_signals: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    hidden_text_removed: Mapped[int] = mapped_column(default=0)
    document_id: Mapped[UUID | None]
    duplicate_of: Mapped[UUID | None]
    review_state: Mapped[str] = mapped_column(default="unreviewed")
    pending_text: Mapped[str | None]
    pending_hash: Mapped[str | None]
    pending_title: Mapped[str | None]
    reviewed_by: Mapped[UUID | None]
    reviewed_at: Mapped[datetime | None]
    last_job_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()
