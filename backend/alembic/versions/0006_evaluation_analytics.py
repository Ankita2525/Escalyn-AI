"""Evaluation summaries and the indexes behind the analytics page. Additive only: no
existing row or column is changed.

Evaluation summaries are written by the harness with the owner connection. The API role can
only read them, so no request can invent a result."""

from alembic import op

revision = "0006"
down_revision = "0005"

TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
STAFF = "current_setting('app.audience', true) = 'staff'"

INDEXES = {
    "analytics_conversations": "conversations (tenant_id, created_at)",
    "analytics_messages": "messages (tenant_id, created_at)",
    "analytics_runs": "agent_runs (tenant_id, created_at)",
    "analytics_actions": "actions (tenant_id, created_at)",
    "analytics_handoffs": "handoffs (tenant_id, created_at)",
}


def upgrade() -> None:
    op.execute(
        """CREATE TABLE eval_runs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  simulated boolean NOT NULL,
  provider text NOT NULL,
  model text NOT NULL,
  started_at timestamptz NOT NULL,
  config jsonb NOT NULL,
  summary jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now())"""
    )
    op.execute("CREATE INDEX ON eval_runs (tenant_id, started_at DESC)")
    op.execute("ALTER TABLE eval_runs ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON eval_runs "
        f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
    )
    op.execute(f"CREATE POLICY staff_only ON eval_runs AS RESTRICTIVE USING ({STAFF})")
    op.execute("GRANT SELECT ON eval_runs TO escalyn_app")
    for name, target in INDEXES.items():
        op.execute(f"CREATE INDEX {name} ON {target}")


def downgrade() -> None:
    for name in INDEXES:
        op.execute(f"DROP INDEX {name}")
    op.execute("DROP TABLE eval_runs")
