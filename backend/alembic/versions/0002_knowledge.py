"""Knowledge base: documents, versions, chunks, ingestion job queue, worker role."""

from alembic import op

revision = "0002"
down_revision = "0001"

TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
STAFF = "COALESCE(current_setting('app.audience', true), '') = 'staff'"
EMBED_DIM = 384  # changing this needs a new migration and a full re-index

TABLES = f"""
CREATE TABLE documents (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
  source_type text NOT NULL CHECK (source_type IN ('pdf','txt','md','csv')),
  visibility text NOT NULL DEFAULT 'internal' CHECK (visibility IN ('public','internal')),
  tags text[] NOT NULL DEFAULT '{{}}',
  current_version_id uuid,
  created_by uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz,
  CHECK (deleted_at IS NULL OR current_version_id IS NULL),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, id, visibility));
CREATE INDEX ON documents (tenant_id, created_at DESC) WHERE deleted_at IS NULL;

CREATE TABLE document_versions (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id uuid NOT NULL,
  version integer NOT NULL CHECK (version > 0),
  content_hash text NOT NULL,
  filename text NOT NULL CHECK (char_length(filename) BETWEEN 1 AND 200),
  byte_size integer NOT NULL CHECK (byte_size > 0),
  content bytea,
  status text NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','processing','ready','failed','superseded','deleted')),
  error text,
  chunk_count integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  indexed_at timestamptz,
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, document_id, id),
  UNIQUE (tenant_id, document_id, version),
  FOREIGN KEY (tenant_id, document_id)
    REFERENCES documents(tenant_id, id) ON DELETE CASCADE);
CREATE INDEX ON document_versions (tenant_id, content_hash);

ALTER TABLE documents ADD CONSTRAINT documents_current_version_fk
  FOREIGN KEY (tenant_id, id, current_version_id)
  REFERENCES document_versions(tenant_id, document_id, id) DEFERRABLE INITIALLY DEFERRED;

-- Invariant: only the current version of a live document has rows here.
-- `visibility` is copied for fast filtering; the composite FK makes it impossible to drift.
CREATE TABLE chunks (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id uuid NOT NULL,
  version_id uuid NOT NULL,
  version_number integer NOT NULL,
  visibility text NOT NULL,
  ordinal integer NOT NULL,
  heading text NOT NULL,
  section_path text NOT NULL,
  content text NOT NULL,
  token_count integer NOT NULL,
  metadata jsonb NOT NULL DEFAULT '{{}}',
  embedding vector({EMBED_DIM}) NOT NULL,
  embedding_model text NOT NULL,
  tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english', heading), 'A') ||
    setweight(to_tsvector('english', content), 'B')) STORED,
  UNIQUE (tenant_id, version_id, ordinal),
  FOREIGN KEY (tenant_id, document_id, version_id)
    REFERENCES document_versions(tenant_id, document_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, document_id, visibility)
    REFERENCES documents(tenant_id, id, visibility) ON UPDATE CASCADE ON DELETE CASCADE);
CREATE INDEX chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX chunks_tsv_gin ON chunks USING gin (tsv);
CREATE INDEX ON chunks (tenant_id, document_id);

CREATE TABLE jobs (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  kind text NOT NULL DEFAULT 'ingest' CHECK (kind IN ('ingest')),
  document_id uuid NOT NULL,
  version_id uuid NOT NULL,
  status text NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
  attempts integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 10),
  run_after timestamptz NOT NULL DEFAULT now(),
  locked_at timestamptz,
  locked_by text,
  last_error text,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  finished_at timestamptz,
  FOREIGN KEY (tenant_id, document_id, version_id)
    REFERENCES document_versions(tenant_id, document_id, id) ON DELETE CASCADE);
CREATE UNIQUE INDEX jobs_one_active_per_version ON jobs (tenant_id, version_id)
  WHERE status IN ('queued','running');
CREATE INDEX jobs_queue ON jobs (run_after, created_at) WHERE status = 'queued';
CREATE INDEX ON jobs (tenant_id, document_id, created_at DESC)
"""

# The only cross-tenant operation the worker has. It returns ids, never document content.
CLAIM_JOB = """
CREATE FUNCTION claim_job(p_worker text, p_lease_seconds integer)
RETURNS TABLE (job_id uuid, job_tenant_id uuid, job_document_id uuid, job_version_id uuid,
               job_attempts integer, job_max_attempts integer)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS $fn$
BEGIN
  -- 1. Recover abandoned jobs (worker crashed or stopped sending heartbeats).
  WITH expired AS (
    SELECT j.id FROM public.jobs j
    WHERE j.status = 'running'
      AND j.locked_at < clock_timestamp() - make_interval(secs => GREATEST(p_lease_seconds, 10))
    FOR UPDATE SKIP LOCKED
  ), recovered AS (
    UPDATE public.jobs j SET
      status = CASE WHEN j.attempts >= j.max_attempts THEN 'failed' ELSE 'queued' END,
      finished_at = CASE WHEN j.attempts >= j.max_attempts THEN clock_timestamp() END,
      locked_at = NULL, locked_by = NULL, run_after = clock_timestamp(),
      last_error = 'Worker stopped responding while processing this job'
    FROM expired WHERE j.id = expired.id
    RETURNING j.version_id AS vid, j.status AS new_status, j.last_error AS err
  )
  UPDATE public.document_versions v SET
    status = CASE WHEN r.new_status = 'failed' THEN 'failed' ELSE 'queued' END,
    error = CASE WHEN r.new_status = 'failed' THEN r.err END
  FROM recovered r WHERE v.id = r.vid AND v.status = 'processing';

  -- 2. Claim one job. SKIP LOCKED lets many workers poll without blocking or double-claiming.
  RETURN QUERY
  UPDATE public.jobs j SET status = 'running', attempts = j.attempts + 1,
    locked_at = clock_timestamp(), locked_by = p_worker
  WHERE j.id = (
    SELECT q.id FROM public.jobs q
    WHERE q.status = 'queued' AND q.run_after <= clock_timestamp()
    ORDER BY q.run_after, q.created_at
    FOR UPDATE SKIP LOCKED LIMIT 1)
  RETURNING j.id, j.tenant_id, j.document_id, j.version_id, j.attempts, j.max_attempts;
END
$fn$
"""

NEW_TABLES = ["documents", "document_versions", "chunks", "jobs"]

GRANTS = {
    # The API cannot create chunks: only the indexing pipeline (worker) can.
    "escalyn_app": {
        "documents": "SELECT, INSERT, UPDATE",
        "document_versions": "SELECT, INSERT, UPDATE",
        "chunks": "SELECT, DELETE",
        "jobs": "SELECT, INSERT, UPDATE",
    },
    # The worker has no access to users, customers, sessions, conversations or messages.
    "escalyn_worker": {
        "documents": "SELECT, UPDATE (current_version_id, updated_at)",
        "document_versions": "SELECT, UPDATE (status, error, chunk_count, indexed_at)",
        "chunks": "SELECT, INSERT, DELETE",
        "jobs": "SELECT, UPDATE (status, locked_at, locked_by, run_after, last_error, finished_at)",
        "audit_log": "INSERT",
    },
}


def _statements(sql: str) -> list[str]:
    lines = [line for line in sql.splitlines() if not line.lstrip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def upgrade() -> None:
    # Filtered HNSW search needs pgvector >= 0.8 (iterative index scans).
    op.execute(
        "DO $$ BEGIN IF (SELECT string_to_array(extversion, '.')::int[] FROM pg_extension "
        "WHERE extname = 'vector') < ARRAY[0,8] THEN "
        "RAISE EXCEPTION 'pgvector 0.8 or newer is required (run ALTER EXTENSION vector UPDATE)'; "
        "END IF; END $$"
    )
    for statement in _statements(TABLES):
        op.execute(statement)

    for table in NEW_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    # RESTRICTIVE policies are ANDed with tenant isolation. They fail closed: unless the
    # transaction explicitly says "staff", only public knowledge exists.
    for table in ["documents", "chunks"]:
        op.execute(
            f"CREATE POLICY audience_visibility ON {table} AS RESTRICTIVE "
            f"USING ({STAFF} OR visibility = 'public') "
            f"WITH CHECK ({STAFF} OR visibility = 'public')"
        )
    for table in ["document_versions", "jobs"]:
        op.execute(
            f"CREATE POLICY staff_only ON {table} AS RESTRICTIVE "
            f"USING ({STAFF}) WITH CHECK ({STAFF})"
        )

    op.execute(CLAIM_JOB)
    op.execute("REVOKE ALL ON FUNCTION claim_job(text, integer) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION claim_job(text, integer) TO escalyn_worker")

    op.execute("GRANT USAGE ON SCHEMA public TO escalyn_worker")
    for role, tables in GRANTS.items():
        for table, privileges in tables.items():
            op.execute(f"GRANT {privileges} ON {table} TO {role}")


def downgrade() -> None:
    op.execute("DROP FUNCTION claim_job(text, integer)")
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_current_version_fk")
    for table in ["jobs", "chunks", "document_versions", "documents"]:
        op.execute(f"DROP TABLE {table}")
    op.execute("REVOKE INSERT ON audit_log FROM escalyn_worker")
    op.execute("REVOKE USAGE ON SCHEMA public FROM escalyn_worker")
