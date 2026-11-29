"""Scoped credentials for the local MCP server (Phase 8A). Additive only: no existing table,
column or row changes.

A credential belongs to one tenant and one issuing user and grants a fixed set of scopes. Only
a SHA-256 hash of the secret is stored. The API role can create, read and revoke credentials of
its tenant (staff context only) and update usage counters; it can never read another tenant's
rows. One narrow SECURITY DEFINER lookup resolves a presented secret's hash before any tenant
context exists, returning only that credential's own row."""

from alembic import op

revision = "0007"
down_revision = "0006"

TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
STAFF = "current_setting('app.audience', true) = 'staff'"


def upgrade() -> None:
    op.execute(
        """CREATE TABLE mcp_credentials (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
  profile text NOT NULL CHECK (profile IN ('staff-read', 'staff-ops')),
  scopes text[] NOT NULL,
  secret_hash text NOT NULL UNIQUE CHECK (secret_hash ~ '^[0-9a-f]{64}$'),
  display_prefix text NOT NULL CHECK (length(display_prefix) <= 16),
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  revoked_by uuid REFERENCES users(id) ON DELETE SET NULL,
  last_used_at timestamptz,
  window_started_at timestamptz,
  window_count integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, user_id) REFERENCES memberships(tenant_id, user_id) ON DELETE CASCADE,
  CHECK (expires_at > created_at))"""
    )
    op.execute("CREATE INDEX ON mcp_credentials (tenant_id, user_id, created_at DESC)")
    op.execute("ALTER TABLE mcp_credentials ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON mcp_credentials "
        f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
    )
    op.execute(f"CREATE POLICY staff_only ON mcp_credentials AS RESTRICTIVE USING ({STAFF})")
    op.execute("GRANT SELECT, INSERT ON mcp_credentials TO escalyn_app")
    op.execute(
        "GRANT UPDATE (revoked_at, revoked_by, last_used_at, window_started_at, window_count) "
        "ON mcp_credentials TO escalyn_app"
    )
    op.execute(
        """CREATE FUNCTION resolve_mcp_credential(lookup text)
RETURNS TABLE (id uuid, tenant_id uuid, user_id uuid, profile text, scopes text[],
               expires_at timestamptz, revoked_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS
'SELECT c.id, c.tenant_id, c.user_id, c.profile, c.scopes, c.expires_at, c.revoked_at
   FROM public.mcp_credentials c WHERE c.secret_hash = lookup'"""
    )
    op.execute("REVOKE ALL ON FUNCTION resolve_mcp_credential(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION resolve_mcp_credential(text) TO escalyn_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION resolve_mcp_credential(text)")
    op.execute("DROP TABLE mcp_credentials")
