"""Foundation schema: tenancy, customers, conversations, audit, row-level security."""

from alembic import op

revision = "0001"
down_revision = None

TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
USER = "NULLIF(current_setting('app.user_id', true), '')::uuid"

TABLES = """
CREATE TABLE tenants (
  id uuid PRIMARY KEY,
  name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
  slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
  clerk_org_id text UNIQUE,
  widget_public_key text NOT NULL UNIQUE,
  settings jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE users (
  id uuid PRIMARY KEY,
  clerk_user_id text UNIQUE,
  email text NOT NULL UNIQUE CHECK (email = lower(email)),
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE memberships (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role text NOT NULL CHECK (role IN ('admin','manager','operator')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, user_id));
CREATE INDEX ON memberships (user_id);

-- Composite foreign keys (tenant_id, x_id) matter: Postgres FK checks bypass RLS, so a plain
-- FK would let a row in tenant A point at a row owned by tenant B.
CREATE TABLE customers (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  external_ref text NOT NULL,
  email text NOT NULL,
  name text NOT NULL,
  verified_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, external_ref),
  UNIQUE (tenant_id, id));

CREATE TABLE customer_sessions (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  customer_id uuid,
  token_hash text NOT NULL UNIQUE,
  verified boolean NOT NULL DEFAULT false,
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (NOT verified OR customer_id IS NOT NULL),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customers(tenant_id, id));

CREATE TABLE conversations (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  session_id uuid NOT NULL,
  customer_id uuid,
  status text NOT NULL DEFAULT 'open'
    CHECK (status IN ('open','awaiting_customer','escalated','resolved')),
  owner_type text NOT NULL DEFAULT 'ai' CHECK (owner_type IN ('ai','human')),
  owner_user_id uuid REFERENCES users(id),
  priority text NOT NULL DEFAULT 'normal' CHECK (priority IN ('low','normal','high','urgent')),
  version integer NOT NULL DEFAULT 0,
  last_message_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, session_id) REFERENCES customer_sessions(tenant_id, id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customers(tenant_id, id));
CREATE INDEX ON conversations (tenant_id, status, last_message_at DESC);
CREATE INDEX ON conversations (tenant_id, session_id);

CREATE TABLE messages (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id uuid NOT NULL,
  role text NOT NULL CHECK (role IN ('customer','ai','operator','system')),
  author_user_id uuid REFERENCES users(id),
  content text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 8000),
  citations jsonb NOT NULL DEFAULT '[]',
  turn_id uuid,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (tenant_id, conversation_id)
    REFERENCES conversations(tenant_id, id) ON DELETE CASCADE);
CREATE INDEX ON messages (tenant_id, conversation_id, created_at);

CREATE TABLE audit_log (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  actor_type text NOT NULL CHECK (actor_type IN ('user','customer','system')),
  actor_id text NOT NULL,
  action text NOT NULL,
  target text NOT NULL,
  detail jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX ON audit_log (tenant_id, created_at)
"""

ISOLATED = [
    "memberships",
    "customers",
    "customer_sessions",
    "conversations",
    "messages",
    "audit_log",
]

# Least privilege: messages and audit_log are append-only for the application.
GRANTS = {
    "tenants": "SELECT, INSERT, UPDATE",
    "users": "SELECT, INSERT, UPDATE",
    "memberships": "SELECT, INSERT, UPDATE, DELETE",
    "customers": "SELECT, INSERT, UPDATE",
    "customer_sessions": "SELECT, INSERT, UPDATE",
    "conversations": "SELECT, INSERT, UPDATE",
    "messages": "SELECT, INSERT",
    "audit_log": "SELECT, INSERT",
}


def _statements(sql: str) -> list[str]:
    lines = [line for line in sql.splitlines() if not line.lstrip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    for statement in _statements(TABLES):
        op.execute(statement)

    # `users` is global (one person can belong to many tenants), so it has no tenant policy.
    for table in ["tenants", *ISOLATED]:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table in ISOLATED:
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    # Before a tenant is chosen, a signed-in user may read only their own memberships/tenants.
    op.execute(f"CREATE POLICY own_memberships ON memberships FOR SELECT USING (user_id = {USER})")
    op.execute(
        f"CREATE POLICY tenant_self ON tenants USING (id = {TENANT}) WITH CHECK (id = {TENANT})"
    )
    op.execute(
        "CREATE POLICY member_tenants ON tenants FOR SELECT USING (EXISTS ("
        f"SELECT 1 FROM memberships m WHERE m.tenant_id = tenants.id AND m.user_id = {USER}))"
    )
    # Two narrow lookups that must work before any tenant context exists. SECURITY DEFINER runs
    # them as the table owner; each returns only an id for an exact match.
    for name, column in [
        ("resolve_widget_key", "widget_public_key"),
        ("resolve_clerk_org", "clerk_org_id"),
    ]:
        op.execute(
            f"CREATE FUNCTION {name}(lookup text) RETURNS uuid LANGUAGE sql STABLE "
            "SECURITY DEFINER SET search_path = public, pg_temp AS "
            f"'SELECT id FROM public.tenants WHERE {column} = lookup'"
        )
        op.execute(f"REVOKE ALL ON FUNCTION {name}(text) FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {name}(text) TO escalyn_app")

    op.execute("GRANT USAGE ON SCHEMA public TO escalyn_app")
    for table, privileges in GRANTS.items():
        op.execute(f"GRANT {privileges} ON {table} TO escalyn_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION resolve_widget_key(text)")
    op.execute("DROP FUNCTION resolve_clerk_org(text)")
    for table in [
        "audit_log",
        "messages",
        "conversations",
        "customer_sessions",
        "customers",
        "memberships",
        "users",
        "tenants",
    ]:
        op.execute(f"DROP TABLE {table} CASCADE")
