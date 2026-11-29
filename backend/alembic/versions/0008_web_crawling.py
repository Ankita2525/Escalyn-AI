"""Website ingestion (Phase 8B). Additive: three new tables, one new function, and on
`documents` a nullable `source_url` plus 'web' in the allowed source types. No existing row
changes.

Crawled pages become ordinary documents (source_type 'web'), ALWAYS created internal; only the
review endpoint (admin) makes one public. A changed page that is already published is kept as a
pending update until reviewed, so new external content never reaches customers unreviewed.
The crawl runner uses the existing API role; the crawler and its egress proxy have no database
access at all."""

from alembic import op

revision = "0008"
down_revision = "0007"

TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
STAFF = "current_setting('app.audience', true) = 'staff'"

TABLES = """
CREATE TABLE crawl_jobs (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  created_by uuid REFERENCES users(id) ON DELETE SET NULL,
  mode text NOT NULL CHECK (mode IN ('page', 'site')),
  start_url text NOT NULL CHECK (length(start_url) <= 2048),
  allowed_host text NOT NULL CHECK (length(allowed_host) <= 253),
  max_pages integer NOT NULL CHECK (max_pages BETWEEN 1 AND 100),
  max_depth integer NOT NULL CHECK (max_depth BETWEEN 0 AND 3),
  status text NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
  cancel_requested boolean NOT NULL DEFAULT false,
  pages_discovered integer NOT NULL DEFAULT 0,
  pages_fetched integer NOT NULL DEFAULT 0,
  pages_new integer NOT NULL DEFAULT 0,
  pages_updated integer NOT NULL DEFAULT 0,
  pages_unchanged integer NOT NULL DEFAULT 0,
  pages_skipped integer NOT NULL DEFAULT 0,
  pages_failed integer NOT NULL DEFAULT 0,
  error text,
  attempts integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 3,
  lease_owner text,
  lease_expires_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz,
  finished_at timestamptz,
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id));
CREATE INDEX ON crawl_jobs (tenant_id, created_at DESC);
CREATE INDEX crawl_jobs_queue ON crawl_jobs (created_at) WHERE status IN ('queued', 'running');
CREATE TABLE web_pages (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  url text NOT NULL CHECK (length(url) <= 2048),
  host text NOT NULL,
  title text NOT NULL DEFAULT '',
  content_hash text,
  etag text,
  last_modified text,
  http_status integer,
  retrieved_at timestamptz,
  extracted_text text NOT NULL DEFAULT '' CHECK (length(extracted_text) <= 200000),
  injection_signals text[] NOT NULL DEFAULT '{}',
  hidden_text_removed integer NOT NULL DEFAULT 0,
  document_id uuid,
  duplicate_of uuid,
  review_state text NOT NULL DEFAULT 'unreviewed'
    CHECK (review_state IN ('unreviewed', 'published', 'update_pending', 'rejected')),
  pending_text text CHECK (length(pending_text) <= 200000),
  pending_hash text,
  pending_title text,
  reviewed_by uuid REFERENCES users(id) ON DELETE SET NULL,
  reviewed_at timestamptz,
  last_job_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, url),
  FOREIGN KEY (tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE);
CREATE INDEX ON web_pages (tenant_id, content_hash);
CREATE TABLE crawl_job_pages (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  job_id uuid NOT NULL,
  url text NOT NULL CHECK (length(url) <= 2048),
  depth integer NOT NULL CHECK (depth BETWEEN 0 AND 3),
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'done', 'skipped', 'failed')),
  outcome text,
  reason text,
  web_page_id uuid,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (job_id, url),
  FOREIGN KEY (tenant_id, job_id) REFERENCES crawl_jobs(tenant_id, id) ON DELETE CASCADE);
CREATE INDEX ON crawl_job_pages (job_id, status, depth, created_at)
"""

# Cross-tenant, like claim_job: recovers expired leases, then claims one job. Returns ids only.
CLAIM = """
CREATE FUNCTION claim_crawl_job(p_owner text, p_lease_seconds integer)
RETURNS TABLE (job_id uuid, job_tenant_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS $fn$
BEGIN
  UPDATE public.crawl_jobs j SET
    status = CASE WHEN j.attempts >= j.max_attempts THEN 'failed' ELSE 'queued' END,
    error = CASE WHEN j.attempts >= j.max_attempts
                 THEN 'The crawl runner stopped responding too many times' END,
    finished_at = CASE WHEN j.attempts >= j.max_attempts THEN clock_timestamp() END,
    lease_owner = NULL, lease_expires_at = NULL, updated_at = clock_timestamp()
  WHERE j.status = 'running' AND j.lease_expires_at < clock_timestamp();
  RETURN QUERY
  UPDATE public.crawl_jobs j SET status = 'running', attempts = j.attempts + 1,
    lease_owner = p_owner,
    lease_expires_at = clock_timestamp() + make_interval(secs => GREATEST(p_lease_seconds, 10)),
    started_at = COALESCE(j.started_at, clock_timestamp()), updated_at = clock_timestamp()
  WHERE j.id = (
    SELECT q.id FROM public.crawl_jobs q WHERE q.status = 'queued'
    ORDER BY q.created_at FOR UPDATE SKIP LOCKED LIMIT 1)
  RETURNING j.id, j.tenant_id;
END
$fn$
"""


def upgrade() -> None:
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_source_type_check")
    op.execute(
        "ALTER TABLE documents ADD CONSTRAINT documents_source_type_check "
        "CHECK (source_type IN ('pdf','txt','md','csv','web'))"
    )
    op.execute(
        "ALTER TABLE documents ADD COLUMN source_url text CHECK (length(source_url) <= 2048)"
    )
    op.execute(
        "CREATE UNIQUE INDEX documents_one_live_per_source_url "
        "ON documents (tenant_id, source_url) WHERE source_url IS NOT NULL AND deleted_at IS NULL"
    )
    for statement in [s.strip() for s in TABLES.split(";") if s.strip()]:
        op.execute(statement)
    for table in ("crawl_jobs", "web_pages", "crawl_job_pages"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
        op.execute(f"CREATE POLICY staff_only ON {table} AS RESTRICTIVE USING ({STAFF})")
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO escalyn_app")
    op.execute(CLAIM)
    op.execute("REVOKE ALL ON FUNCTION claim_crawl_job(text, integer) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION claim_crawl_job(text, integer) TO escalyn_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION claim_crawl_job(text, integer)")
    for table in ("crawl_job_pages", "web_pages", "crawl_jobs"):
        op.execute(f"DROP TABLE {table}")
    # Web documents cannot exist under the old constraint: remove them first (their chunks,
    # versions and jobs cascade). Only website-ingested knowledge is lost by a downgrade.
    op.execute("DELETE FROM documents WHERE source_type = 'web'")
    op.execute("DROP INDEX documents_one_live_per_source_url")
    op.execute("ALTER TABLE documents DROP COLUMN source_url")
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_source_type_check")
    op.execute(
        "ALTER TABLE documents ADD CONSTRAINT documents_source_type_check "
        "CHECK (source_type IN ('pdf','txt','md','csv'))"
    )
