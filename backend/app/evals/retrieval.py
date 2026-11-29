"""Retrieval evaluation: Recall@K for vector, keyword and hybrid search, plus abstention.

    python -m app.evals.retrieval [--out report.json]

Indexes a small labelled corpus into a throwaway tenant with the real parsing, chunking and
embedding code, searches it as the restricted app role, then deletes the tenant.
Needs MIGRATION_DATABASE_URL (setup and cleanup) and DATABASE_URL (searching).
"""

import argparse
import asyncio
import hashlib
import json
import os
import statistics
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.config import KnowledgeSettings
from app.db import Audience, set_context
from app.models import Document, DocumentVersion, Tenant
from app.modules.knowledge.chunker import chunk_blocks
from app.modules.knowledge.embeddings import Embedder, get_embedder
from app.modules.knowledge.indexing import build_chunk_rows, embed_chunks
from app.modules.knowledge.parsers import parse
from app.modules.knowledge.retrieval import Mode, retrieve

DATA = Path(__file__).parent / "data"
KS = (1, 3, 5)
MODES: tuple[Mode, ...] = ("vector", "keyword", "hybrid")


async def _index(
    owner: AsyncEngine, tenant_id: UUID, manifest: list[dict[str, str]], embedder: Embedder
) -> int:
    total = 0
    async with async_sessionmaker(owner)() as db, db.begin():
        db.add(
            Tenant(
                id=tenant_id,
                name="Retrieval eval",
                slug=f"eval-{tenant_id.hex[:20]}",
                widget_public_key=f"wk_eval_{tenant_id.hex}",
            )
        )
        await db.flush()
        for item in manifest:
            data = (DATA / "corpus" / item["file"]).read_bytes()
            source_type = item["file"].rsplit(".", 1)[1]
            drafts = chunk_blocks(parse(source_type, data))
            document = Document(
                id=uuid4(), tenant_id=tenant_id, title=item["title"],
                source_type=source_type, visibility=item["visibility"], tags=[],
            )  # fmt: skip
            db.add(document)
            await db.flush()
            version = DocumentVersion(
                id=uuid4(), tenant_id=tenant_id, document_id=document.id, version=1,
                content_hash=hashlib.sha256(data).hexdigest(), filename=item["file"],
                byte_size=len(data), content=data, status="ready", chunk_count=len(drafts),
            )  # fmt: skip
            db.add(version)
            await db.flush()
            vectors = embed_chunks(embedder, item["title"], drafts)
            db.add_all(build_chunk_rows(document, version, drafts, vectors, embedder.name))
            document.current_version_id = version.id
            await db.flush()
            total += len(drafts)
    return total


async def evaluate(owner_url: str, app_url: str, settings: KnowledgeSettings) -> dict[str, Any]:
    spec = json.loads((DATA / "queries.json").read_text())
    embedder = get_embedder(settings)
    owner, app = create_async_engine(owner_url), create_async_engine(app_url)
    tenant_id = uuid4()
    sessions = async_sessionmaker(app, expire_on_commit=False)

    async def search(query: str, mode: Mode, audience: Audience) -> Any:
        async with sessions() as db, db.begin():
            await set_context(db, tenant_id=tenant_id, audience=audience)
            return await retrieve(
                db, tenant_id=tenant_id, audience=audience, query=query, embedder=embedder,
                settings=settings, top_k=max(KS), mode=mode,
            )  # fmt: skip

    try:
        chunk_total = await _index(owner, tenant_id, spec["documents"], embedder)
        titles = {d["file"]: d["title"] for d in spec["documents"]}
        report: dict[str, Any] = {
            "embedding_model": embedder.name,
            "simulated_embeddings": settings.embedding_provider == "hash",
            "documents": len(spec["documents"]),
            "chunks": chunk_total,
            "answerable_queries": len(spec["answerable"]),
            "unanswerable_queries": len(spec["unanswerable"]),
            "modes": {},
        }
        for mode in MODES:
            recalls: dict[int, list[float]] = {k: [] for k in KS}
            reciprocal: list[float] = []
            misses: list[str] = []
            accepted = 0
            best_answerable: list[float] = []
            for case in spec["answerable"]:
                result = await search(case["query"], mode, "staff")
                relevant = case["relevant"]
                ranks: list[int | None] = []
                for target in relevant:
                    ranks.append(
                        next(
                            (
                                i
                                for i, p in enumerate(result.candidates, 1)
                                if p.document_title == titles[target["file"]]
                                and target["contains"].lower() in p.content.lower()
                            ),
                            None,
                        )
                    )
                for k in KS:
                    found = sum(1 for r in ranks if r is not None and r <= k)
                    recalls[k].append(found / len(relevant))
                first = min((r for r in ranks if r), default=None)
                reciprocal.append(1 / first if first else 0.0)
                if first is None:
                    misses.append(case["query"])
                accepted += result.sufficient
                sims = [p.similarity for p in result.candidates if p.similarity is not None]
                if sims:
                    best_answerable.append(max(sims))
            abstained = 0
            best_unanswerable: list[float] = []
            for query in spec["unanswerable"]:
                result = await search(query, mode, "staff")
                abstained += not result.sufficient
                sims = [p.similarity for p in result.candidates if p.similarity is not None]
                if sims:
                    best_unanswerable.append(max(sims))
            report["modes"][mode] = {
                **{f"recall@{k}": round(statistics.mean(v), 3) for k, v in recalls.items()},
                "mrr": round(statistics.mean(reciprocal), 3),
                "answerable_accepted": f"{accepted}/{len(spec['answerable'])}",
                "unanswerable_abstained": f"{abstained}/{len(spec['unanswerable'])}",
                "misses": misses,
            }
            if mode == "vector":
                report["similarity_for_threshold_tuning"] = {
                    "answerable_min": round(min(best_answerable), 3),
                    "answerable_median": round(statistics.median(best_answerable), 3),
                    "unanswerable_median": round(statistics.median(best_unanswerable), 3),
                    "unanswerable_max": round(max(best_unanswerable), 3),
                }
        internal = {d["title"] for d in spec["documents"] if d["visibility"] == "internal"}
        leaks = 0
        every_query = [c["query"] for c in spec["answerable"]] + spec["unanswerable"]
        for query in every_query:
            result = await search(query, "hybrid", "public")
            leaks += sum(p.document_title in internal for p in result.candidates)
        report["internal_chunks_returned_to_public"] = leaks
        return report
    finally:
        async with owner.begin() as conn:
            await conn.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await owner.dispose()
        await app.dispose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = asyncio.run(
        evaluate(
            os.environ["MIGRATION_DATABASE_URL"], os.environ["DATABASE_URL"], KnowledgeSettings()
        )
    )
    if report["simulated_embeddings"]:
        print("*** DETERMINISTIC SIMULATION: hash embeddings. Not a measure of the model. ***")
    print(json.dumps(report, indent=2))
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n")
    if report["internal_chunks_returned_to_public"]:
        raise SystemExit("FAILED: internal content reached the public audience")


if __name__ == "__main__":
    main()
