"""Least privilege for the crawl runner (Phase 8B closeout). Grants only; no data change.

`escalyn_crawl` (created with its password by app.bootstrap_db; created NOLOGIN here if
missing, so this migration also runs where the secret is not configured) may:
- claim crawl jobs (claim_crawl_job) and update their progress;
- read/write the crawl frontier and page records;
- create INTERNAL web documents (restrictive policy) and their versions and ingest jobs, and
  update only a document's title and timestamp (never its visibility);
- write audit rows.
Nothing else: no users, members, customers, conversations, messages, actions, notes, chunks,
settings or credentials. Row-level security applies as for every role. claim_crawl_job is
revoked from the API role, which never needed it."""

from alembic import op

revision = "0009"
down_revision = "0008"

GRANTS = {
    "crawl_jobs": "SELECT, UPDATE",
    "crawl_job_pages": "SELECT, INSERT, UPDATE",
    "web_pages": "SELECT, INSERT, UPDATE",
    # UPDATE only of the title and timestamp: this role can never change visibility.
    "documents": "SELECT, INSERT, UPDATE (title, updated_at)",
    "document_versions": "SELECT, INSERT",
    "jobs": "SELECT, INSERT",
    "audit_log": "INSERT",
}


def upgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'escalyn_crawl') "
        "THEN CREATE ROLE escalyn_crawl NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS; "
        "END IF; END $$"
    )
    op.execute("GRANT USAGE ON SCHEMA public TO escalyn_crawl")
    for table, privileges in GRANTS.items():
        op.execute(f"GRANT {privileges} ON {table} TO escalyn_crawl")
    op.execute("GRANT EXECUTE ON FUNCTION claim_crawl_job(text, integer) TO escalyn_crawl")
    op.execute("REVOKE EXECUTE ON FUNCTION claim_crawl_job(text, integer) FROM escalyn_app")
    # Even a compromised runner can only ever create INTERNAL web documents.
    op.execute(
        "CREATE POLICY crawl_inserts_internal_web_only ON documents AS RESTRICTIVE FOR INSERT "
        "TO escalyn_crawl WITH CHECK (visibility = 'internal' AND source_type = 'web')"
    )


def downgrade() -> None:
    op.execute("DROP POLICY crawl_inserts_internal_web_only ON documents")
    op.execute("GRANT EXECUTE ON FUNCTION claim_crawl_job(text, integer) TO escalyn_app")
    op.execute("REVOKE EXECUTE ON FUNCTION claim_crawl_job(text, integer) FROM escalyn_crawl")
    for table in GRANTS:
        op.execute(f"REVOKE ALL ON {table} FROM escalyn_crawl")
    op.execute("REVOKE USAGE ON SCHEMA public FROM escalyn_crawl")
    # The role itself is cluster-wide and may hold a password: it is left in place.
