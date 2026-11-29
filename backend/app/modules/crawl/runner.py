"""Crawl runner: claims crawl jobs and turns fetched pages into knowledge documents.

    python -m app.modules.crawl.runner      (the `crawl-runner` compose service)

It never touches the network itself: every fetch is an RPC to the isolated crawler, whose only
route out is the egress proxy. It uses the API database role (it creates documents, versions
and ingest jobs exactly like an upload), under tenant row-level security for every write.

Per page, in ONE transaction: web_pages upsert, document/version (or a pending update for an
already published page), the job page's outcome and the job counters. A crash mid-page rolls
the page back; the lease then expires and the job resumes from its frontier, so a restart never
duplicates documents and never touches published content.
"""

import asyncio
import base64
import hashlib
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import CrawlLimits, CrawlSettings
from app.db import set_context
from app.models import CrawlJob, CrawlJobPage, Document, DocumentVersion, WebPage
from app.modules.crawl.extract import Extracted, ExtractionError, extract_isolated
from app.modules.knowledge.documents import MAX_DOCUMENTS_PER_TENANT, _add_version
from app.modules.knowledge.files import ValidatedFile
from app.modules.tenancy.service import audit
from crawler import robots
from crawler.urls import UrlRefused, canonical

log = structlog.get_logger()
Fetcher = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
MIN_TEXT_CHARS = 40
ROBOTS_PRODUCT = "EscalynCrawler"  # the product token in crawler.fetch.USER_AGENT
FETCHED = {"new", "updated", "update_pending", "unchanged", "duplicate", "noindex", "empty",
           "bad_type", "http_error", "extraction", "limit"}  # fmt: skip


def rpc_fetcher(base_url: str) -> Fetcher:
    async def fetch(payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
            res = await client.post(f"{base_url.rstrip('/')}/fetch", json=payload)
        res.raise_for_status()
        result: dict[str, Any] = res.json()
        return result

    return fetch


@dataclass
class Robots:
    rules: robots.Rules  # robots.DisallowAll when it could not be determined safely
    delay: float
    note: str = ""

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        return self.rules.allowed(parts.path + (f"?{parts.query}" if parts.query else ""))


class Runner:
    def __init__(
        self,
        settings: CrawlLimits,
        sessions: async_sessionmaker[AsyncSession],
        fetcher: Fetcher,
        owner: str | None = None,
    ) -> None:
        self.settings, self.sessions, self.fetcher = settings, sessions, fetcher
        self.owner = owner or f"crawl-runner-{uuid4().hex[:8]}"
        self.test_hosts = frozenset(
            h.strip().lower() for h in settings.crawl_test_hosts.split(",") if h.strip()
        )

    # ---- job lifecycle ---------------------------------------------------------------------
    async def claim(self) -> tuple[UUID, UUID] | None:
        async with self.sessions() as db, db.begin():
            row = (
                await db.execute(
                    text("SELECT * FROM claim_crawl_job(:o, :l)"),
                    {"o": self.owner, "l": self.settings.crawl_lease_seconds},
                )
            ).first()
        return (row.job_id, row.job_tenant_id) if row else None

    async def run_once(self) -> bool:
        claimed = await self.claim()
        if claimed is None:
            return False
        await self.process(*claimed)
        return True

    async def _job(self, db: AsyncSession, tenant: UUID, job_id: UUID) -> CrawlJob:
        await set_context(db, tenant_id=tenant, audience="staff")
        job = await db.get(CrawlJob, job_id, with_for_update=True)
        assert job is not None  # noqa: S101
        return job

    async def _finish(
        self, tenant: UUID, job_id: UUID, status: str, error: str | None = None
    ) -> None:
        async with self.sessions() as db, db.begin():
            job = await self._job(db, tenant, job_id)
            if job.lease_owner != self.owner:
                return  # someone else took over (our lease expired): leave it to them
            if status == "cancelled":
                await db.execute(
                    update(CrawlJobPage)
                    .where(CrawlJobPage.job_id == job_id, CrawlJobPage.status == "queued")
                    .values(status="skipped", outcome="cancelled", reason="job cancelled")
                )
            job.status, job.error = status, error
            job.finished_at = job.updated_at = datetime.now(UTC)
            job.lease_owner = job.lease_expires_at = None

    async def process(self, job_id: UUID, tenant: UUID) -> None:
        async with self.sessions() as db, db.begin():
            job = await self._job(db, tenant, job_id)
            start, host, mode = job.start_url, job.allowed_host, job.mode
            await db.execute(
                insert(CrawlJobPage)
                .values(id=uuid4(), tenant_id=tenant, job_id=job_id, url=start, depth=0)
                .on_conflict_do_nothing(index_elements=["job_id", "url"])
            )
        robots = await self._robots(start)
        await asyncio.sleep(robots.delay)  # robots.txt was a request to the site too
        while True:
            async with self.sessions() as db, db.begin():
                job = await self._job(db, tenant, job_id)
                if job.lease_owner != self.owner:
                    return
                if job.cancel_requested:
                    cancel = True
                else:
                    cancel = False
                    job.lease_expires_at = datetime.now(UTC) + timedelta(
                        seconds=self.settings.crawl_lease_seconds
                    )
                    page = await db.scalar(
                        select(CrawlJobPage)
                        .where(CrawlJobPage.job_id == job_id, CrawlJobPage.status == "queued")
                        .order_by(CrawlJobPage.depth, CrawlJobPage.created_at)
                        .limit(1)
                    )
                    max_pages, max_depth = job.max_pages, job.max_depth
            if cancel:
                await self._finish(tenant, job_id, "cancelled")
                return
            if page is None:
                await self._finish(tenant, job_id, "completed")
                return
            try:
                await self._page(
                    tenant,
                    job_id,
                    page.id,
                    page.url,
                    page.depth,
                    host,
                    mode,
                    max_pages,
                    max_depth,
                    robots,
                )
            except Exception as exc:  # one bad page must not stop the job
                log.warning("crawl_page_failed", error=type(exc).__name__)
                await self._outcome(
                    tenant,
                    job_id,
                    page.id,
                    "failed",
                    "error",
                    f"internal error ({type(exc).__name__})",
                )
            await asyncio.sleep(robots.delay)

    # ---- robots.txt ------------------------------------------------------------------------
    async def _robots(self, start_url: str) -> Robots:
        target = canonical(start_url, test_hosts=self.test_hosts)
        delay = self.settings.crawl_delay_seconds
        try:
            res = await self.fetcher(
                {
                    "url": f"{target.origin}/robots.txt",
                    "kind": "robots",
                    "allowed_host": target.host,
                }
            )
        except (httpx.HTTPError, ValueError):
            return Robots(robots.DisallowAll(), delay, "robots.txt could not be checked")
        status, code = res.get("status"), res.get("http_status")
        # RFC 9309 2.3.1.3 treats every 4xx as "unavailable = no rules". Deliberately stricter:
        # 401/403 mean the site denies access, and 429 means "slow down": crawl nothing.
        if (status == "http_error" and isinstance(code, int) and 400 <= code < 500
                and code not in (401, 403, 429)):  # fmt: skip
            log.info("crawl_robots", host=target.host, outcome="no rules", http_status=code)
            return Robots(robots.Rules(), delay)
        if status != "ok":  # 5xx, 429, timeouts, refused redirects, wrong type: fail closed
            reason = res.get("reason") or status
            log.info("crawl_robots", host=target.host, outcome="disallow all", reason=reason)
            return Robots(robots.DisallowAll(), delay, f"robots.txt unavailable ({reason})")
        body = base64.b64decode(res["body"]).decode("utf-8", errors="replace")
        rules = robots.parse(body, product=ROBOTS_PRODUCT)
        log.info("crawl_robots", host=target.host, outcome="rules", rules=len(rules.rules),
                 crawl_delay=rules.crawl_delay)  # fmt: skip
        if rules.crawl_delay is not None:
            delay = max(delay, min(rules.crawl_delay, 10.0))
        return Robots(rules, delay)

    # ---- one page --------------------------------------------------------------------------
    async def _outcome(
        self,
        tenant: UUID,
        job_id: UUID,
        page_id: UUID,
        status: str,
        outcome: str,
        reason: str | None = None,
        web_page_id: UUID | None = None,
    ) -> None:
        counter = {
            "new": "pages_new",
            "updated": "pages_updated",
            "unchanged": "pages_unchanged",
            "update_pending": "pages_updated",
            "duplicate": "pages_skipped",
        }.get(outcome, "pages_failed" if status == "failed" else "pages_skipped")
        async with self.sessions() as db, db.begin():
            await self._record(
                db, tenant, job_id, page_id, status, outcome, reason, web_page_id, counter
            )

    async def _record(
        self,
        db: AsyncSession,
        tenant: UUID,
        job_id: UUID,
        page_id: UUID,
        status: str,
        outcome: str,
        reason: str | None,
        web_page_id: UUID | None,
        counter: str,
    ) -> None:
        await set_context(db, tenant_id=tenant, audience="staff")
        await db.execute(
            update(CrawlJobPage)
            .where(CrawlJobPage.id == page_id, CrawlJobPage.status == "queued")
            .values(
                status=status,
                outcome=outcome,
                reason=(reason or "")[:300] or None,
                web_page_id=web_page_id,
                updated_at=datetime.now(UTC),
            )
        )
        values: dict[str, Any] = {
            counter: getattr(CrawlJob, counter) + 1,
            "updated_at": datetime.now(UTC),
        }
        if outcome in FETCHED:  # a response actually arrived for this page
            values["pages_fetched"] = CrawlJob.pages_fetched + 1
        await db.execute(update(CrawlJob).where(CrawlJob.id == job_id).values(**values))

    async def _page(
        self,
        tenant: UUID,
        job_id: UUID,
        page_id: UUID,
        url: str,
        depth: int,
        host: str,
        mode: str,
        max_pages: int,
        max_depth: int,
        robots: Robots,
    ) -> None:
        if not robots.allowed(url):
            await self._outcome(
                tenant,
                job_id,
                page_id,
                "skipped",
                "robots",
                robots.note or "disallowed by robots.txt",
            )
            return
        async with self.sessions() as db, db.begin():
            await set_context(db, tenant_id=tenant, audience="staff")
            known = await db.scalar(
                select(WebPage).where(WebPage.tenant_id == tenant, WebPage.url == url)
            )
        payload: dict[str, Any] = {"url": url, "allowed_host": host}
        if known and known.content_hash and known.document_id:  # duplicates are re-checked
            payload["if_none_match"] = known.etag
            payload["if_modified_since"] = known.last_modified
        res = await self.fetcher(payload)
        if res["status"] == "not_modified" and known:
            await self._unchanged(tenant, job_id, page_id, known.id)
            return
        if res["status"] != "ok":
            status = "skipped" if res["status"] in ("bad_type", "refused") else "failed"
            await self._outcome(
                tenant, job_id, page_id, status, res["status"], res.get("reason") or res["status"]
            )
            return
        final = res.get("url") or url
        try:
            page = await asyncio.to_thread(extract_isolated, base64.b64decode(res["body"]), final)
        except ExtractionError as exc:
            await self._outcome(tenant, job_id, page_id, "failed", "extraction", str(exc))
            return
        if page.noindex:
            await self._outcome(
                tenant, job_id, page_id, "skipped", "noindex", "the page asks not to be indexed"
            )
            return
        if len(page.text) < MIN_TEXT_CHARS:
            await self._outcome(tenant, job_id, page_id, "skipped", "empty", "no readable text")
            return
        await self._store(tenant, job_id, page_id, final, host, page, res)
        if mode == "site" and depth < max_depth:
            await self._enqueue(tenant, job_id, host, page.links, depth + 1, max_pages)

    async def _unchanged(self, tenant: UUID, job_id: UUID, page_id: UUID, web_page: UUID) -> None:
        async with self.sessions() as db, db.begin():
            await set_context(db, tenant_id=tenant, audience="staff")
            await db.execute(
                update(WebPage)
                .where(WebPage.id == web_page)
                .values(retrieved_at=datetime.now(UTC), last_job_id=job_id)
            )
            await self._record(
                db, tenant, job_id, page_id, "done", "unchanged", None, web_page, "pages_unchanged"
            )

    async def _enqueue(
        self, tenant: UUID, job_id: UUID, host: str, links: list[str], depth: int, max_pages: int
    ) -> None:
        urls: list[str] = []
        for link in links:
            try:
                target = canonical(link, test_hosts=self.test_hosts)
            except UrlRefused:
                continue
            if target.host == host:
                urls.append(target.url)
        async with self.sessions() as db, db.begin():
            await set_context(db, tenant_id=tenant, audience="staff")
            count = await db.scalar(select(func.count()).where(CrawlJobPage.job_id == job_id)) or 0
            for u in dict.fromkeys(urls):
                if count >= max_pages:
                    break
                inserted = await db.execute(
                    insert(CrawlJobPage)
                    .values(id=uuid4(), tenant_id=tenant, job_id=job_id, url=u, depth=depth)
                    .on_conflict_do_nothing(index_elements=["job_id", "url"])
                    .returning(CrawlJobPage.id)
                )
                if inserted.first() is not None:
                    count += 1
            await db.execute(
                update(CrawlJob).where(CrawlJob.id == job_id).values(pages_discovered=count)
            )

    async def _store(
        self,
        tenant: UUID,
        job_id: UUID,
        page_id: UUID,
        url: str,
        host: str,
        page: Extracted,
        res: dict[str, Any],
    ) -> None:
        digest = hashlib.sha256(page.text.encode()).hexdigest()
        now = datetime.now(UTC)
        async with self.sessions() as db, db.begin():
            await set_context(db, tenant_id=tenant, audience="staff")
            job = await db.get(CrawlJob, job_id)
            assert job is not None  # noqa: S101
            wp = await db.scalar(
                select(WebPage)
                .where(WebPage.tenant_id == tenant, WebPage.url == url)
                .with_for_update()
            )
            meta = {
                "etag": res.get("etag"),
                "last_modified": res.get("last_modified"),
                "http_status": res.get("http_status"),
                "retrieved_at": now,
                "injection_signals": page.signals,
                "hidden_text_removed": page.hidden_chars_removed,
                "last_job_id": job_id,
                "updated_at": now,
            }
            if wp is None:
                twin = await db.scalar(
                    select(WebPage)
                    .where(
                        WebPage.tenant_id == tenant,
                        WebPage.content_hash == digest,
                        WebPage.document_id.is_not(None),
                    )
                    .limit(1)
                )
                wp = WebPage(
                    id=uuid4(),
                    tenant_id=tenant,
                    url=url,
                    host=host,
                    title=page.title or url,
                    content_hash=digest,
                    extracted_text=page.text,
                    **meta,
                )
                db.add(wp)
                await db.flush()
                if twin is not None:  # same text already ingested under another URL
                    wp.duplicate_of = twin.id
                    await self._record(
                        db,
                        tenant,
                        job_id,
                        page_id,
                        "done",
                        "duplicate",
                        f"same content as {twin.url}"[:300],
                        wp.id,
                        "pages_skipped",
                    )
                    return
                document = await self._new_document(db, tenant, job.created_by, url, page, digest)
                if document is None:
                    await self._record(
                        db,
                        tenant,
                        job_id,
                        page_id,
                        "failed",
                        "limit",
                        "document limit reached",
                        wp.id,
                        "pages_failed",
                    )
                    return
                wp.document_id = document.id
                await self._record(
                    db, tenant, job_id, page_id, "done", "new", None, wp.id, "pages_new"
                )
                return
            for key, value in meta.items():
                setattr(wp, key, value)
            if wp.content_hash == digest and wp.document_id is not None:
                if wp.review_state == "update_pending":  # the site went back to the published text
                    wp.review_state = "published"
                    wp.pending_text = wp.pending_hash = wp.pending_title = None
                await self._record(
                    db, tenant, job_id, page_id, "done", "unchanged", None, wp.id, "pages_unchanged"
                )
                return
            if wp.document_id is None:  # a duplicate (or deleted) page: is its text elsewhere?
                twin = await db.scalar(
                    select(WebPage).where(
                        WebPage.tenant_id == tenant, WebPage.content_hash == digest,
                        WebPage.document_id.is_not(None), WebPage.id != wp.id,
                    ).limit(1)
                )  # fmt: skip
                if twin is not None:
                    wp.content_hash, wp.extracted_text, wp.duplicate_of = digest, page.text, twin.id
                    await self._record(db, tenant, job_id, page_id, "done", "duplicate",
                                       f"same content as {twin.url}"[:300], wp.id,
                                       "pages_skipped")  # fmt: skip
                    return
            if wp.review_state == "published":
                # Never auto-publish new external content: hold it for review.
                wp.pending_text, wp.pending_hash = page.text, digest
                wp.pending_title = page.title or wp.title
                wp.review_state = "update_pending"
                await self._record(
                    db,
                    tenant,
                    job_id,
                    page_id,
                    "done",
                    "update_pending",
                    "published page changed: review required",
                    wp.id,
                    "pages_updated",
                )
                return
            if wp.review_state == "update_pending":
                wp.pending_text, wp.pending_hash = page.text, digest
                await self._record(
                    db,
                    tenant,
                    job_id,
                    page_id,
                    "done",
                    "update_pending",
                    "published page changed again: review required",
                    wp.id,
                    "pages_updated",
                )
                return
            wp.content_hash, wp.extracted_text = digest, page.text
            wp.title = page.title or wp.title
            if wp.document_id is None:  # its document was deleted: a fresh, internal one
                document = await self._new_document(db, tenant, job.created_by, url, page, digest)
                if document is None:
                    await self._record(db, tenant, job_id, page_id, "failed", "limit",
                                       "document limit reached", wp.id, "pages_failed")  # fmt: skip
                    return
                wp.document_id, wp.duplicate_of = document.id, None
                await self._record(db, tenant, job_id, page_id, "done", "new", None, wp.id,
                                   "pages_new")  # fmt: skip
                return
            await self._new_version(db, tenant, wp.document_id, url, page, digest)
            await self._record(
                db, tenant, job_id, page_id, "done", "updated", None, wp.id, "pages_updated"
            )

    @staticmethod
    def _file(url: str, page: Extracted, digest: str) -> ValidatedFile:
        name = url.split("://", 1)[-1].replace("/", "_")[:180] + ".md"
        return ValidatedFile(
            filename=name, source_type="web", data=page.text.encode(), content_hash=digest
        )

    async def _new_document(
        self,
        db: AsyncSession,
        tenant: UUID,
        user: UUID | None,
        url: str,
        page: Extracted,
        digest: str,
    ) -> Document | None:
        count = await db.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.tenant_id == tenant, Document.deleted_at.is_(None))
        )
        if (count or 0) >= MAX_DOCUMENTS_PER_TENANT:
            return None
        document = Document(
            id=uuid4(),
            tenant_id=tenant,
            title=(page.title or url)[:200],
            source_type="web",
            visibility="internal",
            tags=["web"],
            created_by=user,
            source_url=url,
        )
        db.add(document)
        await db.flush()
        await _add_version(db, document, self._file(url, page, digest), 1)
        audit(
            db,
            tenant,
            "system",
            user or uuid4(),
            "web_page.ingested",
            document.id,
            {"url": url, "visibility": "internal"},
        )
        return document

    async def _new_version(
        self,
        db: AsyncSession,
        tenant: UUID,
        document_id: UUID,
        url: str,
        page: Extracted,
        digest: str,
    ) -> None:
        document = await db.get(Document, document_id, with_for_update=True)
        assert document is not None  # noqa: S101
        latest = await db.scalar(
            select(func.max(DocumentVersion.version)).where(
                DocumentVersion.tenant_id == tenant, DocumentVersion.document_id == document_id
            )
        )
        await _add_version(db, document, self._file(url, page, digest), (latest or 0) + 1)
        document.title = (page.title or document.title)[:200]
        document.updated_at = datetime.now(UTC)


async def main() -> None:
    from sqlalchemy.ext.asyncio import create_async_engine

    settings = CrawlSettings()
    if not settings.crawler_rpc_url:
        print("crawl-runner: CRAWLER_RPC_URL is not set; website ingestion is unavailable",
              file=sys.stderr)  # fmt: skip
    engine = create_async_engine(settings.runner_database_url(), pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    runner = Runner(settings, sessions, rpc_fetcher(settings.crawler_rpc_url))
    while True:
        try:
            if not await runner.run_once():
                await asyncio.sleep(2)
        except Exception as exc:  # keep polling; the lease makes the job recoverable
            log.warning("crawl_runner_error", error=type(exc).__name__)
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
