"""Staff knowledge-base routes. Every role can read and search; admins and managers edit."""

import re
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on

from app.api.v1.schemas import Out, Strict
from app.auth.deps import DB, Config, CurrentPrincipal, Principal, require_role
from app.errors import problem
from app.models import Document, DocumentVersion, Job
from app.modules.knowledge import documents as service
from app.modules.knowledge.embeddings import Embedder, get_embedder
from app.modules.knowledge.files import InvalidUpload, ValidatedFile, validate_upload
from app.modules.knowledge.retrieval import MAX_QUERY_CHARS, Filters, Mode, retrieve

router = APIRouter(tags=["knowledge"])
Editor = Annotated[Principal, Depends(require_role("admin", "manager"))]
Visibility = Literal["public", "internal"]
SourceType = Literal["pdf", "txt", "md", "csv"]
TAG = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def embedder_dependency(settings: Config) -> Embedder:
    try:
        return get_embedder(settings)
    except Exception as exc:
        raise HTTPException(503, "The embedding model is not available") from exc


class VersionOut(Out):
    version: int
    status: str
    error: str | None
    filename: str
    byte_size: int
    chunk_count: int
    created_at: datetime
    indexed_at: datetime | None


class JobOut(Out):
    status: str
    attempts: int
    max_attempts: int
    last_error: str | None


class DocumentOut(BaseModel):
    id: UUID
    title: str
    source_type: str
    visibility: str
    tags: list[str]
    updated_at: datetime
    searchable_version: int | None
    latest: VersionOut | None
    job: JobOut | None


class DocumentDetail(DocumentOut):
    versions: list[VersionOut]


async def _describe(db: DB, tenant_id: UUID, rows: list[Document]) -> list[DocumentDetail]:
    ids = [d.id for d in rows]
    versions = (
        await db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.tenant_id == tenant_id, DocumentVersion.document_id.in_(ids))
            .order_by(DocumentVersion.version.desc())
        )
    ).all()
    jobs = (
        await db.scalars(
            select(Job)
            .where(Job.tenant_id == tenant_id, Job.document_id.in_(ids))
            .ext(distinct_on(Job.document_id))
            .order_by(Job.document_id, Job.created_at.desc())
        )
    ).all()
    latest_job = {j.document_id: j for j in jobs}
    result = []
    for d in rows:
        mine = [v for v in versions if v.document_id == d.id]
        live = next((v.version for v in mine if v.id == d.current_version_id), None)
        job = latest_job.get(d.id)
        result.append(
            DocumentDetail(
                id=d.id,
                title=d.title,
                source_type=d.source_type,
                visibility=d.visibility,
                tags=d.tags,
                updated_at=d.updated_at,
                searchable_version=live,
                latest=VersionOut.model_validate(mine[0]) if mine else None,
                job=JobOut.model_validate(job) if job else None,
                versions=[VersionOut.model_validate(v) for v in mine],
            )
        )
    return result


async def _one(db: DB, tenant_id: UUID, document: Document) -> DocumentDetail:
    # Reload: server defaults and trigger-free bulk updates are not in the identity map.
    await db.flush()
    await db.refresh(document)
    return (await _describe(db, tenant_id, [document]))[0]


async def _read_upload(upload: UploadFile, limit: int) -> ValidatedFile:
    data = await upload.read(limit + 1)
    try:
        return validate_upload(upload.filename or "", data, limit)
    except InvalidUpload as exc:
        raise HTTPException(422, str(exc)) from None


def _duplicate(exc: service.DuplicateContent) -> JSONResponse:
    return problem(
        409, "This exact file is already in the knowledge base", document_id=str(exc.document_id)
    )


def _parse_tags(raw: str) -> list[str]:
    tags = sorted({t.strip().lower() for t in raw.split(",") if t.strip()})
    if len(tags) > 10 or not all(TAG.fullmatch(t) for t in tags):
        raise HTTPException(422, "Use at most 10 tags made of letters, digits and hyphens")
    return tags


@router.get("/documents")
async def list_documents(db: DB, principal: CurrentPrincipal) -> list[DocumentOut]:
    rows = (
        await db.scalars(
            select(Document)
            .where(Document.tenant_id == principal.tenant_id, Document.deleted_at.is_(None))
            .order_by(Document.created_at.desc())
        )
    ).all()
    return list(await _describe(db, principal.tenant_id, list(rows)))


@router.post("/documents", status_code=201, response_model=DocumentDetail)
async def upload_document(
    db: DB,
    settings: Config,
    principal: Editor,
    file: Annotated[UploadFile, File()],
    # Defaults to the safe choice: nothing reaches customers unless someone says so.
    visibility: Annotated[Visibility, Form()] = "internal",
    title: Annotated[str, Form(max_length=200)] = "",
    tags: Annotated[str, Form(max_length=500)] = "",
) -> DocumentDetail | JSONResponse:
    validated = await _read_upload(file, settings.max_upload_bytes)
    clean = " ".join("".join(c for c in title if c.isprintable()).split())
    try:
        document = await service.create_document(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            title=clean or validated.filename.rsplit(".", 1)[0],
            visibility=visibility,
            tags=_parse_tags(tags),
            file=validated,
        )
    except service.DuplicateContent as exc:
        return _duplicate(exc)
    return await _one(db, principal.tenant_id, document)


@router.get("/documents/{document_id}")
async def get_document(document_id: UUID, db: DB, principal: CurrentPrincipal) -> DocumentDetail:
    document = await service.get_document(db, principal.tenant_id, document_id)
    return await _one(db, principal.tenant_id, document)


@router.post("/documents/{document_id}/versions", status_code=201, response_model=DocumentDetail)
async def upload_version(
    document_id: UUID,
    db: DB,
    settings: Config,
    principal: Editor,
    file: Annotated[UploadFile, File()],
) -> DocumentDetail | JSONResponse:
    validated = await _read_upload(file, settings.max_upload_bytes)
    try:
        document = await service.add_version(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            document_id=document_id,
            file=validated,
        )
    except service.DuplicateContent as exc:
        return _duplicate(exc)
    return await _one(db, principal.tenant_id, document)


@router.post("/documents/{document_id}/reindex", status_code=202)
async def reindex_document(document_id: UUID, db: DB, principal: Editor) -> DocumentDetail:
    document = await service.reindex(
        db, tenant_id=principal.tenant_id, user_id=principal.user_id, document_id=document_id
    )
    return await _one(db, principal.tenant_id, document)


class DocumentPatch(Strict):
    visibility: Visibility


@router.patch("/documents/{document_id}")
async def update_document(
    document_id: UUID, body: DocumentPatch, db: DB, principal: Editor
) -> DocumentDetail:
    document = await service.set_visibility(
        db,
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        document_id=document_id,
        visibility=body.visibility,
    )
    return await _one(db, principal.tenant_id, document)


@router.delete("/documents/{document_id}", status_code=204)
async def remove_document(document_id: UUID, db: DB, principal: Editor) -> Response:
    await service.delete_document(
        db, tenant_id=principal.tenant_id, user_id=principal.user_id, document_id=document_id
    )
    return Response(status_code=204)


class SearchIn(Strict):
    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_CHARS)
    ]
    # "public" previews exactly what a customer-facing agent would be allowed to see.
    audience: Literal["staff", "public"] = "staff"
    mode: Mode = "hybrid"
    top_k: Annotated[int, Field(ge=1, le=20)] = 5
    document_ids: Annotated[list[UUID], Field(max_length=50)] = []
    source_types: Annotated[list[SourceType], Field(max_length=4)] = []
    tags: Annotated[list[str], Field(max_length=10)] = []


class SearchOut(BaseModel):
    sufficient: bool
    abstain_reason: str | None
    citations: list[dict[str, Any]]
    results: list[dict[str, Any]]
    embedding_model: str
    simulated_embeddings: bool


@router.post("/knowledge/search")
async def search(
    body: SearchIn,
    db: DB,
    settings: Config,
    principal: CurrentPrincipal,
    embedder: Annotated[Embedder, Depends(embedder_dependency)],
) -> SearchOut:
    result = await retrieve(
        db,
        tenant_id=principal.tenant_id,
        audience=body.audience,
        query=body.query,
        embedder=embedder,
        settings=settings,
        filters=Filters(body.document_ids, body.source_types, body.tags),
        top_k=body.top_k,
        mode=body.mode,
    )
    return SearchOut(
        sufficient=result.sufficient,
        abstain_reason=result.abstain_reason,
        citations=[asdict(c) for c in result.citations],
        results=[asdict(p) for p in result.candidates],
        embedding_model=embedder.name,
        simulated_embeddings=settings.embedding_provider == "hash",
    )
