"""Turning chunk drafts into rows. Shared by the worker and the retrieval evaluation."""

from uuid import uuid4

from app.models import Chunk, Document, DocumentVersion
from app.modules.knowledge.chunker import ChunkDraft
from app.modules.knowledge.embeddings import Embedder


def heading_for(title: str, section_path: str) -> str:
    return f"{title} > {section_path}" if section_path else title


def embed_chunks(embedder: Embedder, title: str, drafts: list[ChunkDraft]) -> list[list[float]]:
    # The heading is embedded with the text: "30 days" means little without "Returns".
    return embedder.embed_passages(
        [f"{heading_for(title, d.section_path)}\n{d.content}" for d in drafts]
    )


def build_chunk_rows(
    document: Document,
    version: DocumentVersion,
    drafts: list[ChunkDraft],
    vectors: list[list[float]],
    model_name: str,
) -> list[Chunk]:
    return [
        Chunk(
            id=uuid4(),
            tenant_id=document.tenant_id,
            document_id=document.id,
            version_id=version.id,
            version_number=version.version,
            visibility=document.visibility,
            ordinal=d.ordinal,
            heading=heading_for(document.title, d.section_path),
            section_path=d.section_path,
            content=d.content,
            token_count=d.token_count,
            meta=d.metadata,
            embedding=vector,
            embedding_model=model_name,
        )
        for d, vector in zip(drafts, vectors, strict=True)
    ]
