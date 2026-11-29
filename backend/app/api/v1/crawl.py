"""Website ingestion (Phase 8B): crawl jobs and the review of crawled pages.

Admins and managers start and cancel crawls and read results; ONLY admins publish a crawled
page (or a pending update) to customers. Crawled pages are internal until then. None of these
routes is in app.auth.mcp.MCP_ROUTES, so MCP credentials are refused (deny by default)."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import func, select

from app.api.v1.schemas import Out, Strict
from app.auth.deps import DB, Config, Principal, require_role
from app.models import CrawlJob, CrawlJobPage, Document, DocumentVersion, WebPage
from app.modules.knowledge import documents as service
from app.modules.knowledge.files import ValidatedFile
from app.modules.tenancy.service import audit
from crawler.urls import UrlRefused, canonical

router = APIRouter(prefix="/knowledge", tags=["website ingestion"])
Editor = Annotated[Principal, Depends(require_role("admin", "manager"))]
Admin = Annotated[Principal, Depends(require_role("admin"))]
PREVIEW_CHARS = 200_000  # the whole stored text: reviewers see exactly what is published


class CrawlIn(Strict):
    url: Annotated[str, Field(min_length=8, max_length=2048)]
    mode: Literal["page", "site"] = "page"
    max_pages: Annotated[int, Field(ge=1, le=100)] = 10
    max_depth: Annotated[int, Field(ge=0, le=3)] = 1


class CrawlOut(Out):
    id: UUID
    mode: str
    start_url: str
    allowed_host: str
    max_pages: int
    max_depth: int
    status: str
    cancel_requested: bool
    pages_discovered: int
    pages_fetched: int
    pages_new: int
    pages_updated: int
    pages_unchanged: int
    pages_skipped: int
    pages_failed: int
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobPageOut(Out):
    id: UUID
    url: str
    depth: int
    status: str
    outcome: str | None
    reason: str | None
    web_page_id: UUID | None


class CrawlDetail(CrawlOut):
    pages: list[JobPageOut]


class WebPageOut(Out):
    id: UUID
    url: str
    title: str
    review_state: str
    document_id: UUID | None
    visibility: str | None = None
    indexing: str | None = None  # the current version's status: queued/processing/ready/failed
    retrieved_at: datetime | None
    http_status: int | None
    injection_signals: list[str]
    hidden_text_removed: int
    duplicate_of: UUID | None
    reviewed_at: datetime | None


class WebPageDetail(WebPageOut):
    preview: str
    preview_truncated: bool
    pending_preview: str | None
    pending_hash: str | None
    etag: str | None
    last_modified: str | None
    content_hash: str | None


class PublishIn(Strict):
    # sha256 of the text the reviewer read (content_hash, or pending_hash for an update). The
    # server publishes only if it still matches, so a re-crawl between review and approval can
    # never publish unreviewed text.
    content_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    acknowledge_signals: bool = False


def _detail_url(url: str, settings: Config) -> tuple[str, str]:
    hosts = frozenset(h.strip().lower() for h in settings.crawl_test_hosts.split(",") if h.strip())
    try:
        target = canonical(url, test_hosts=hosts)
    except UrlRefused as exc:
        raise HTTPException(422, f"URL refused: {exc}") from None
    return target.url, target.host


@router.post("/crawls", status_code=201)
async def start_crawl(body: CrawlIn, db: DB, principal: Editor, settings: Config) -> CrawlOut:
    if not settings.crawler_rpc_url:
        raise HTTPException(503, "Website ingestion is not configured on this deployment")
    url, host = _detail_url(body.url, settings)
    now = datetime.now(UTC)
    active = await db.scalar(
        select(func.count()).where(
            CrawlJob.tenant_id == principal.tenant_id, CrawlJob.status.in_(["queued", "running"])
        )
    )
    if (active or 0) >= settings.crawl_max_active_jobs:
        raise HTTPException(409, "Too many crawls in progress: wait or cancel one")
    today = await db.scalar(
        select(func.count()).where(
            CrawlJob.tenant_id == principal.tenant_id, CrawlJob.created_at > now - timedelta(days=1)
        )
    )
    if (today or 0) >= settings.crawl_jobs_per_day:
        raise HTTPException(429, "Daily crawl limit reached for this organization")
    single = body.mode == "page"
    job = CrawlJob(
        id=uuid4(),
        tenant_id=principal.tenant_id,
        created_by=principal.user_id,
        mode=body.mode,
        start_url=url,
        allowed_host=host,
        max_pages=1 if single else min(body.max_pages, settings.crawl_max_pages),
        max_depth=0 if single else min(body.max_depth, settings.crawl_max_depth),
    )
    db.add(job)
    audit(
        db,
        principal.tenant_id,
        "user",
        principal.user_id,
        "crawl.created",
        job.id,
        {"url": url, "mode": body.mode},
    )
    await db.flush()
    await db.refresh(job)
    return CrawlOut.model_validate(job)


@router.get("/crawls")
async def list_crawls(db: DB, principal: Editor) -> list[CrawlOut]:
    rows = await db.scalars(
        select(CrawlJob)
        .where(CrawlJob.tenant_id == principal.tenant_id)
        .order_by(CrawlJob.created_at.desc())
        .limit(50)
    )
    return [CrawlOut.model_validate(r) for r in rows]


async def _job(db: DB, principal: Principal, job_id: UUID, lock: bool = False) -> CrawlJob:
    query = select(CrawlJob).where(CrawlJob.id == job_id, CrawlJob.tenant_id == principal.tenant_id)
    job = await db.scalar(query.with_for_update() if lock else query)
    if job is None:
        raise HTTPException(404, "Crawl not found")
    return job


@router.get("/crawls/{job_id}")
async def crawl_detail(job_id: UUID, db: DB, principal: Editor) -> CrawlDetail:
    job = await _job(db, principal, job_id)
    pages = await db.scalars(
        select(CrawlJobPage)
        .where(CrawlJobPage.job_id == job.id)
        .order_by(CrawlJobPage.depth, CrawlJobPage.created_at)
        .limit(200)
    )
    return CrawlDetail(
        **CrawlOut.model_validate(job).model_dump(),
        pages=[JobPageOut.model_validate(p) for p in pages],
    )


@router.post("/crawls/{job_id}/cancel")
async def cancel_crawl(job_id: UUID, db: DB, principal: Editor) -> CrawlOut:
    job = await _job(db, principal, job_id, lock=True)
    if job.status in ("completed", "failed", "cancelled"):
        raise HTTPException(409, f"This crawl already ended ({job.status})")
    now = datetime.now(UTC)
    job.cancel_requested, job.updated_at = True, now
    if job.status == "queued":  # never started: nothing to stop
        job.status, job.finished_at = "cancelled", now
    audit(db, principal.tenant_id, "user", principal.user_id, "crawl.cancelled", job.id, {})
    await db.flush()
    return CrawlOut.model_validate(job)


async def _page_out(db: DB, page: WebPage) -> dict[str, object]:
    out = WebPageOut.model_validate(page).model_dump()
    if page.document_id:
        row = (
            await db.execute(
                select(Document.visibility, DocumentVersion.status)
                .join(DocumentVersion, DocumentVersion.document_id == Document.id, isouter=True)
                .where(Document.id == page.document_id)
                .order_by(DocumentVersion.version.desc())
                .limit(1)
            )
        ).first()
        if row:
            out["visibility"], out["indexing"] = row.visibility, row.status
    return out


@router.get("/web-pages")
async def list_web_pages(
    db: DB,
    principal: Editor,
    state: Literal["unreviewed", "published", "update_pending", "rejected"] | None = None,
) -> list[WebPageOut]:
    query = select(WebPage).where(WebPage.tenant_id == principal.tenant_id)
    if state:
        query = query.where(WebPage.review_state == state)
    rows = await db.scalars(query.order_by(WebPage.updated_at.desc()).limit(200))
    return [WebPageOut(**await _page_out(db, r)) for r in rows]


async def _page(db: DB, principal: Principal, page_id: UUID, lock: bool = False) -> WebPage:
    query = select(WebPage).where(WebPage.id == page_id, WebPage.tenant_id == principal.tenant_id)
    page = await db.scalar(query.with_for_update() if lock else query)
    if page is None:
        raise HTTPException(404, "Page not found")
    return page


@router.get("/web-pages/{page_id}")
async def web_page_detail(page_id: UUID, db: DB, principal: Editor) -> WebPageDetail:
    page = await _page(db, principal, page_id)
    return WebPageDetail(
        **await _page_out(db, page),
        preview=page.extracted_text[:PREVIEW_CHARS],
        preview_truncated=len(page.extracted_text) > PREVIEW_CHARS,
        pending_preview=page.pending_text[:PREVIEW_CHARS] if page.pending_text else None,
        pending_hash=page.pending_hash,
        etag=page.etag,
        last_modified=page.last_modified,
        content_hash=page.content_hash,
    )


@router.post("/web-pages/{page_id}/publish")
async def publish(page_id: UUID, body: PublishIn, db: DB, principal: Admin) -> WebPageDetail:
    page = await _page(db, principal, page_id, lock=True)
    if page.document_id is None:
        raise HTTPException(409, "This page has no document (duplicate or not ingested)")
    if page.injection_signals and not body.acknowledge_signals:
        raise HTTPException(
            409,
            "This page contains possible instructions to an AI "
            f"({', '.join(page.injection_signals)}): review and acknowledge",
        )
    updating = page.review_state == "update_pending" and bool(page.pending_text)
    if body.content_hash != (page.pending_hash if updating else page.content_hash):
        raise HTTPException(409, "The page changed after you reviewed it: review it again")
    document = await service.get_document(db, principal.tenant_id, page.document_id, lock=True)
    now = datetime.now(UTC)
    if updating and page.pending_text and page.pending_hash:
        latest = await db.scalar(
            select(func.max(DocumentVersion.version)).where(
                DocumentVersion.tenant_id == principal.tenant_id,
                DocumentVersion.document_id == document.id,
            )
        )
        await service._add_version(
            db,
            document,
            ValidatedFile(
                filename=document.title[:180] + ".md",
                source_type="web",
                data=page.pending_text.encode(),
                content_hash=page.pending_hash,
            ),
            (latest or 0) + 1,
        )
        page.extracted_text, page.content_hash = page.pending_text, page.pending_hash
        page.title = page.pending_title or page.title
        page.pending_text = page.pending_hash = page.pending_title = None
        action = "web_page.update_published"
    else:
        # What becomes public must be exactly the reviewed text: the searchable version has
        # that hash and no newer version is waiting to replace it.
        current = await db.get(DocumentVersion, document.current_version_id) if (
            document.current_version_id) else None  # fmt: skip
        latest = await db.scalar(
            select(DocumentVersion.id)
            .where(DocumentVersion.tenant_id == principal.tenant_id,
                   DocumentVersion.document_id == document.id)
            .order_by(DocumentVersion.version.desc()).limit(1)
        )  # fmt: skip
        if current is None or current.content_hash != body.content_hash or latest != current.id:
            raise HTTPException(409, "This page is still being indexed: try again shortly")
        await service.set_visibility(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            document_id=document.id,
            visibility="public",
            via_review=True,
        )
        action = "web_page.published"
    page.review_state, page.reviewed_by, page.reviewed_at, page.updated_at = (
        "published",
        principal.user_id,
        now,
        now,
    )
    audit(
        db,
        principal.tenant_id,
        "user",
        principal.user_id,
        action,
        page.id,
        {"url": page.url, "acknowledged_signals": page.injection_signals},
    )
    await db.flush()
    return await web_page_detail(page.id, db, principal)


@router.post("/web-pages/{page_id}/unpublish")
async def unpublish(page_id: UUID, db: DB, principal: Admin) -> WebPageDetail:
    page = await _page(db, principal, page_id, lock=True)
    if page.document_id:
        await service.set_visibility(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            document_id=page.document_id,
            visibility="internal",
            via_review=True,
        )
    # A pending update is discarded: the next crawl brings the current text as a new version.
    page.review_state = "unreviewed"
    page.pending_text = page.pending_hash = page.pending_title = None
    page.updated_at = datetime.now(UTC)
    audit(
        db,
        principal.tenant_id,
        "user",
        principal.user_id,
        "web_page.unpublished",
        page.id,
        {"url": page.url},
    )
    await db.flush()
    return await web_page_detail(page.id, db, principal)


@router.post("/web-pages/{page_id}/reject")
async def reject(page_id: UUID, db: DB, principal: Editor) -> WebPageDetail:
    page = await _page(db, principal, page_id, lock=True)
    if page.review_state == "published":
        raise HTTPException(409, "Unpublish the page first")
    page.review_state, page.updated_at = "rejected", datetime.now(UTC)
    audit(
        db,
        principal.tenant_id,
        "user",
        principal.user_id,
        "web_page.rejected",
        page.id,
        {"url": page.url},
    )
    await db.flush()
    return await web_page_detail(page.id, db, principal)
