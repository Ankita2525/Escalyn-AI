"""Document lifecycle used by the staff API: upload, new version, re-index, delete.

Lock order everywhere (API and worker): document row first, then job rows.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, Document, DocumentVersion, Job, WebPage
from app.modules.knowledge.files import ValidatedFile
from app.modules.tenancy.service import audit

MAX_DOCUMENTS_PER_TENANT = 500


class DuplicateContent(Exception):
    def __init__(self, document_id: UUID) -> None:
        self.document_id = document_id


async def _reject_duplicate(db: AsyncSession, tenant_id: UUID, content_hash: str) -> None:
    """Duplicate = identical bytes already live (searchable) or on the way in this tenant.
    Deleted, superseded and failed versions do not count. The advisory lock makes two
    simultaneous uploads of one file take turns."""
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"{tenant_id}:{content_hash}"},
    )
    existing = await db.scalar(
        select(Document.id)
        .join(
            DocumentVersion,
            (DocumentVersion.tenant_id == Document.tenant_id)
            & (DocumentVersion.document_id == Document.id),
        )
        .where(
            Document.tenant_id == tenant_id,
            Document.deleted_at.is_(None),
            DocumentVersion.content_hash == content_hash,
            (DocumentVersion.id == Document.current_version_id)
            | DocumentVersion.status.in_(["queued", "processing"]),
        )
        .limit(1)
    )
    if existing:
        raise DuplicateContent(existing)


async def _add_version(
    db: AsyncSession, document: Document, file: ValidatedFile, number: int
) -> DocumentVersion:
    version = DocumentVersion(
        id=uuid4(),
        tenant_id=document.tenant_id,
        document_id=document.id,
        version=number,
        content_hash=file.content_hash,
        filename=file.filename,
        byte_size=len(file.data),
        content=file.data,
    )
    db.add(version)
    await db.flush()
    db.add(Job(tenant_id=document.tenant_id, document_id=document.id, version_id=version.id))
    await db.flush()
    return version


async def create_document(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    user_id: UUID,
    title: str,
    visibility: str,
    tags: list[str],
    file: ValidatedFile,
) -> Document:
    await _reject_duplicate(db, tenant_id, file.content_hash)
    count = await db.scalar(
        select(func.count())
        .select_from(Document)
        .where(Document.tenant_id == tenant_id, Document.deleted_at.is_(None))
    )
    if (count or 0) >= MAX_DOCUMENTS_PER_TENANT:
        raise HTTPException(409, "Document limit reached for this organization")
    document = Document(
        id=uuid4(),
        tenant_id=tenant_id,
        title=title,
        source_type=file.source_type,
        visibility=visibility,
        tags=tags,
        created_by=user_id,
    )
    db.add(document)
    await db.flush()
    await _add_version(db, document, file, 1)
    audit(
        db, tenant_id, "user", user_id, "document.created", document.id, {"visibility": visibility}
    )
    return document


async def get_document(
    db: AsyncSession, tenant_id: UUID, document_id: UUID, *, lock: bool = False
) -> Document:
    query = select(Document).where(
        Document.tenant_id == tenant_id,
        Document.id == document_id,
        Document.deleted_at.is_(None),
    )
    if lock:
        query = query.with_for_update()
    document = await db.scalar(query)
    if document is None:
        raise HTTPException(404, "Document not found")
    return document


async def add_version(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, document_id: UUID, file: ValidatedFile
) -> Document:
    document = await get_document(db, tenant_id, document_id, lock=True)
    if document.source_type == "web":  # its content comes only from the crawl + review flow
        raise HTTPException(409, "Website pages are updated by re-crawling, not by upload")
    if file.source_type != document.source_type:
        raise HTTPException(409, f"A new version must also be a .{document.source_type} file")
    await _reject_duplicate(db, tenant_id, file.content_hash)
    latest = await db.scalar(
        select(func.max(DocumentVersion.version)).where(
            DocumentVersion.tenant_id == tenant_id, DocumentVersion.document_id == document_id
        )
    )
    version = await _add_version(db, document, file, (latest or 0) + 1)
    document.updated_at = datetime.now(UTC)
    audit(
        db,
        tenant_id,
        "user",
        user_id,
        "document.version_added",
        document_id,
        {"version": version.version},
    )
    return document


async def reindex(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, document_id: UUID
) -> Document:
    """Re-parse and re-embed the newest version. A ready version stays searchable until the
    new chunks replace it in a single transaction."""
    document = await get_document(db, tenant_id, document_id, lock=True)
    version = await db.scalar(
        select(DocumentVersion)
        .where(DocumentVersion.tenant_id == tenant_id, DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version.desc())
        .limit(1)
    )
    if version is None:
        raise HTTPException(409, "Nothing to re-index")
    active = await db.scalar(
        select(Job.id).where(
            Job.tenant_id == tenant_id,
            Job.version_id == version.id,
            Job.status.in_(["queued", "running"]),
        )
    )
    if active:
        raise HTTPException(409, "This version is already queued or being processed")
    if version.status == "failed":
        version.status, version.error = "queued", None
    db.add(Job(tenant_id=tenant_id, document_id=document_id, version_id=version.id))
    audit(db, tenant_id, "user", user_id, "document.reindex_requested", document_id)
    await db.flush()
    return document


async def set_visibility(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    user_id: UUID,
    document_id: UUID,
    visibility: str,
    via_review: bool = False,
) -> Document:
    document = await get_document(db, tenant_id, document_id, lock=True)
    if document.source_type == "web" and not via_review:
        # Crawled pages are untrusted external content: only the admin review changes who sees
        # them (both ways, so the review state and the visibility never disagree).
        raise HTTPException(409, "Website pages are published through Knowledge > Website sources")
    if document.visibility != visibility:
        # ON UPDATE CASCADE rewrites chunks.visibility inside this same transaction.
        document.visibility = visibility
        document.updated_at = datetime.now(UTC)
        audit(
            db,
            tenant_id,
            "user",
            user_id,
            "document.visibility_changed",
            document_id,
            {"visibility": visibility},
        )
        await db.flush()
    return document


async def delete_document(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, document_id: UUID
) -> None:
    """One transaction: chunks gone, jobs cancelled, stored file bytes erased."""
    document = await get_document(db, tenant_id, document_id, lock=True)
    now = datetime.now(UTC)
    await db.execute(
        delete(Chunk).where(Chunk.tenant_id == tenant_id, Chunk.document_id == document_id)
    )
    await db.execute(
        update(Job)
        .where(
            Job.tenant_id == tenant_id,
            Job.document_id == document_id,
            Job.status.in_(["queued", "running"]),
        )
        .values(status="cancelled", finished_at=now, locked_at=None, locked_by=None)
    )
    await db.execute(
        update(DocumentVersion)
        .where(DocumentVersion.tenant_id == tenant_id, DocumentVersion.document_id == document_id)
        .values(status="deleted", content=None, chunk_count=0)
    )
    if document.source_type == "web":
        # Like the file bytes: the crawled text goes too. A later import starts from scratch
        # (new internal document, new review).
        await db.execute(
            update(WebPage)
            .where(WebPage.tenant_id == tenant_id, WebPage.document_id == document_id)
            .values(document_id=None, review_state="unreviewed", content_hash=None, etag=None,
                    last_modified=None, extracted_text="", pending_text=None, pending_hash=None,
                    pending_title=None, injection_signals=[], updated_at=now)
        )  # fmt: skip
    document.current_version_id = None
    document.deleted_at = document.updated_at = now
    audit(db, tenant_id, "user", user_id, "document.deleted", document_id)
    await db.flush()
