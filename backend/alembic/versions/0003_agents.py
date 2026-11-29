"""Agent runtime: runs (also the per-conversation turn lock), traces, handoffs, suggestions.

LangGraph checkpoint tables live in schema `lg` and are created by `app.setup_checkpoints`
(the library owns that DDL), which also puts tenant row-level security on them.
"""

from alembic import op

revision = "0003"
down_revision = "0002"

TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"

TABLES = [
    """CREATE TABLE agent_runs (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id uuid NOT NULL,
  turn_id uuid NOT NULL,
  input_message_id uuid NOT NULL,
  mode text NOT NULL CHECK (mode IN ('multi','single')),
  provider text NOT NULL,
  model text NOT NULL,
  simulated boolean NOT NULL,
  status text NOT NULL DEFAULT 'running'
    CHECK (status IN ('running','completed','suppressed','interrupted','failed','abandoned')),
  outcome text,
  expected_version integer NOT NULL,
  lease_owner text,
  lease_expires_at timestamptz,
  attempts integer NOT NULL DEFAULT 1,
  hops integer NOT NULL DEFAULT 0,
  llm_calls integer NOT NULL DEFAULT 0,
  tool_calls integer NOT NULL DEFAULT 0,
  tokens_in integer,
  tokens_out integer,
  latency_ms integer,
  error_code text,
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, turn_id),
  FOREIGN KEY (tenant_id, conversation_id)
    REFERENCES conversations(tenant_id, id) ON DELETE CASCADE)""",
    # The database, not application memory, guarantees one running turn per conversation.
    """CREATE UNIQUE INDEX agent_runs_one_running ON agent_runs (tenant_id, conversation_id)
  WHERE status = 'running'""",
    "CREATE INDEX ON agent_runs (tenant_id, conversation_id, created_at)",
    """CREATE TABLE trace_events (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  run_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('node','llm','tool','policy','retry','error','checkpoint')),
  agent text NOT NULL,
  name text NOT NULL,
  status text NOT NULL,
  started_at timestamptz NOT NULL,
  duration_ms integer NOT NULL,
  tokens_in integer,
  tokens_out integer,
  attrs jsonb NOT NULL DEFAULT '{}',
  FOREIGN KEY (tenant_id, run_id) REFERENCES agent_runs(tenant_id, id) ON DELETE CASCADE)""",
    "CREATE INDEX ON trace_events (tenant_id, run_id, id)",
    """CREATE TABLE handoffs (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id uuid NOT NULL,
  run_id uuid NOT NULL,
  summary jsonb NOT NULL,
  reason text NOT NULL,
  category text NOT NULL,
  priority text NOT NULL CHECK (priority IN ('low','normal','high','urgent')),
  accepted_by uuid REFERENCES users(id),
  accepted_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, run_id),
  FOREIGN KEY (tenant_id, conversation_id)
    REFERENCES conversations(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, run_id) REFERENCES agent_runs(tenant_id, id) ON DELETE CASCADE)""",
    """CREATE TABLE operator_suggestions (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id uuid NOT NULL,
  run_id uuid NOT NULL,
  content text NOT NULL,
  citations jsonb NOT NULL DEFAULT '[]',
  suppressed_reason text NOT NULL,
  used boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, run_id),
  FOREIGN KEY (tenant_id, conversation_id)
    REFERENCES conversations(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, run_id) REFERENCES agent_runs(tenant_id, id) ON DELETE CASCADE)""",
    # A turn can publish at most one AI message, however often it is resumed.
    """CREATE UNIQUE INDEX messages_one_ai_reply_per_turn ON messages (tenant_id, turn_id)
  WHERE role = 'ai' AND turn_id IS NOT NULL""",
]

GRANTS = {
    "agent_runs": "SELECT, INSERT, UPDATE",
    "trace_events": "SELECT, INSERT",
    "handoffs": "SELECT, INSERT, UPDATE",
    "operator_suggestions": "SELECT, INSERT, UPDATE",
}


def upgrade() -> None:
    for statement in TABLES:
        op.execute(statement)
    for table, privileges in GRANTS.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
        op.execute(f"GRANT {privileges} ON {table} TO escalyn_app")


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS lg CASCADE")
    op.execute("DROP INDEX messages_one_ai_reply_per_turn")
    for table in ["operator_suggestions", "handoffs", "trace_events", "agent_runs"]:
        op.execute(f"DROP TABLE {table}")
