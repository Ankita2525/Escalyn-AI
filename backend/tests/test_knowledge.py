"""Ingestion, versioning, deletion, worker failure handling and permission-aware retrieval,
against a real Postgres with the real restricted roles."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app import worker as worker_module
from app.config import KnowledgeSettings, WorkerSettings
from app.db import assert_safe_db_role, get_sessionmaker, set_context
from app.evals.retrieval import evaluate
from app.modules.knowledge.embeddings import HashEmbedder
from app.modules.knowledge.retrieval import retrieve
from app.worker import LeaseLost, Worker
from tests.conftest import APP_URL, OWNER_URL, WORKER_URL
from tests.helpers import customer, login

RETURNS = b"# Returns\n\n## Window\nReturns are accepted within 30 days of delivery.\n"
RETURNS_V2 = b"# Returns\n\n## Window\nReturns are accepted within 45 days of delivery.\n"
SECRET = b"# Playbook\n\nRefunds above 100 dollars need manager approval.\n"
QUESTION = "returns accepted within days of delivery"


@pytest.fixture
async def worker_engine(owner: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(WORKER_URL)
    yield engine
    await engine.dispose()


@pytest.fixture
def worker(worker_engine: AsyncEngine) -> Worker:
    return Worker(worker_engine, WorkerSettings(), HashEmbedder(), "worker-a")


@pytest.fixture
async def admin(client: AsyncClient) -> dict[str, str]:
    return await login(client, "admin@acme.example", "acme")


@pytest.fixture
async def globex(client: AsyncClient) -> dict[str, str]:
    return await login(client, "admin@globex.example", "globex")


async def upload(
    c: AsyncClient, headers: dict[str, str], data: bytes = RETURNS, name: str = "returns.md",
    visibility: str = "public", **form: str,
) -> Response:  # fmt: skip
    return await c.post(
        "/api/v1/documents", headers=headers, files={"file": (name, data)},
        data={"visibility": visibility, **form},
    )  # fmt: skip


async def new_version(c: AsyncClient, headers: dict[str, str], doc: str, data: bytes) -> Response:
    return await c.post(
        f"/api/v1/documents/{doc}/versions", headers=headers, files={"file": ("returns.md", data)}
    )


async def indexed(c: AsyncClient, headers: dict[str, str], worker: Worker, **kw: Any) -> str:
    res = await upload(c, headers, **kw)
    assert res.status_code == 201, res.text
    assert await worker.run_once() == "ready"
    document_id: str = res.json()["id"]
    return document_id


async def get(c: AsyncClient, headers: dict[str, str], doc: str) -> dict[str, Any]:
    result: dict[str, Any] = (await c.get(f"/api/v1/documents/{doc}", headers=headers)).json()
    return result


async def search(c: AsyncClient, headers: dict[str, str], query: str, **body: Any) -> Any:
    res = await c.post("/api/v1/knowledge/search", headers=headers, json={"query": query, **body})
    assert res.status_code == 200, res.text
    return res.json()


async def sql(engine: AsyncEngine, statement: str, **params: Any) -> list[Any]:
    async with engine.begin() as conn:
        result = await conn.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def contents(owner: AsyncEngine) -> list[str]:
    return [r[0] for r in await sql(owner, "SELECT content FROM chunks ORDER BY ordinal")]


async def tenant_id(owner: AsyncEngine, slug: str = "acme") -> UUID:
    return (await sql(owner, "SELECT id FROM tenants WHERE slug=:s", s=slug))[0][0]


async def make_due(owner: AsyncEngine) -> None:
    await sql(owner, "UPDATE jobs SET run_after = now() WHERE status = 'queued'")


async def expire_lease(owner: AsyncEngine) -> None:
    await sql(owner, "UPDATE jobs SET locked_at = now() - interval '1 hour' WHERE status='running'")


# --- ingestion and search -------------------------------------------------------------------


async def test_upload_index_search_with_citation(
    client: AsyncClient, admin: dict[str, str], worker: Worker
) -> None:
    res = await upload(client, admin, tags="policy, returns")
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["searchable_version"] is None and body["latest"]["status"] == "queued"
    assert (await search(client, admin, QUESTION))["sufficient"] is False
    assert await worker.run_once() == "ready"
    assert await worker.run_once() is None
    doc = await get(client, admin, body["id"])
    assert doc["searchable_version"] == 1 and doc["job"]["status"] == "succeeded"
    found = await search(client, admin, QUESTION)
    assert found["sufficient"] and found["simulated_embeddings"]
    citation = found["citations"][0]
    assert citation["document_title"] == "returns" and citation["version"] == 1
    assert citation["section_path"] == "Returns > Window" and "30 days" in citation["snippet"]
    assert found["results"][0]["vector_rank"] == 1 and found["results"][0]["keyword_rank"] == 1


async def test_every_supported_format_is_indexed(
    client: AsyncClient, admin: dict[str, str], worker: Worker
) -> None:
    from tests.test_knowledge_units import PDF

    files = {"a.pdf": PDF, "b.txt": b"WARRANTY\n\nOne year.", "c.csv": b"question,answer\nQ?,A\n"}
    for name, data in files.items():
        await indexed(client, admin, worker, data=data, name=name)
    found = await search(client, admin, "blinking red light motor overheated")
    assert found["citations"][0]["page"] == 2


@pytest.mark.parametrize("mode", ["hybrid", "vector", "keyword"])
async def test_insufficient_evidence_abstains(
    client: AsyncClient, admin: dict[str, str], worker: Worker, mode: str
) -> None:
    await indexed(client, admin, worker)
    found = await search(client, admin, "cryptocurrency staking rewards", mode=mode)
    assert found["sufficient"] is False and found["citations"] == []
    assert found["abstain_reason"] in ("no_matching_content", "below_evidence_threshold")


async def test_stopword_and_operator_queries_are_safe(
    client: AsyncClient, admin: dict[str, str], worker: Worker
) -> None:
    await indexed(client, admin, worker)
    for query in ["the and of", "' | & ! :* <-> )(", "'); DROP TABLE chunks;--", "e-mail's \\"]:
        await search(client, admin, query)


async def test_metadata_filters(client: AsyncClient, admin: dict[str, str], worker: Worker) -> None:
    first = await indexed(client, admin, worker, tags="returns")
    await indexed(
        client, admin, worker, data=b"Returns accepted within days of delivery in stores.",
        name="store.txt", tags="stores",
    )  # fmt: skip

    async def ids(**f: Any) -> set[str]:
        return {r["document_id"] for r in (await search(client, admin, QUESTION, **f))["results"]}

    assert len(await ids()) == 2
    assert await ids(tags=["returns"]) == {first}
    assert await ids(document_ids=[first]) == {first}
    assert first not in await ids(source_types=["txt"])
    assert await ids(source_types=["pdf"]) == set()


# --- visibility and tenancy -----------------------------------------------------------------


async def test_internal_knowledge_never_reaches_the_public_audience(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine
) -> None:
    await indexed(client, admin, worker, data=SECRET, name="playbook.md", visibility="internal")
    query = "refunds above 100 dollars need manager approval"
    assert (await search(client, admin, query))["sufficient"]
    preview = await search(client, admin, query, audience="public")
    assert preview["results"] == [] and not preview["sufficient"]

    acme = await tenant_id(owner)
    args: dict[str, Any] = dict(
        tenant_id=acme, query=query, embedder=HashEmbedder(), settings=KnowledgeSettings()
    )
    # A customer-context transaction that wrongly asks for "staff" still gets nothing:
    # retrieve() can only narrow permissions.
    async with get_sessionmaker()() as db, db.begin():
        await set_context(db, tenant_id=acme)
        assert (await retrieve(db, audience="staff", **args)).candidates == []
        for table in ["chunks", "documents", "document_versions", "jobs"]:
            assert await db.scalar(text(f"SELECT count(*) FROM {table}")) == 0
    # Narrowing is temporary: the staff transaction keeps its own rights afterwards.
    async with get_sessionmaker()() as db, db.begin():
        await set_context(db, tenant_id=acme, audience="staff")
        assert (await retrieve(db, audience="public", **args)).candidates == []
        assert (await retrieve(db, audience="staff", **args)).sufficient


async def test_visibility_change_applies_to_chunks_atomically(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine
) -> None:
    doc = await indexed(client, admin, worker)
    for visibility, visible in [("internal", False), ("public", True)]:
        res = await client.patch(
            f"/api/v1/documents/{doc}", headers=admin, json={"visibility": visibility}
        )
        assert res.status_code == 200, res.text
        assert {r[0] for r in await sql(owner, "SELECT visibility FROM chunks")} == {visibility}
        found = await search(client, admin, QUESTION, audience="public")
        assert bool(found["results"]) is visible


async def test_default_visibility_is_internal(client: AsyncClient, admin: dict[str, str]) -> None:
    res = await client.post("/api/v1/documents", headers=admin, files={"file": ("a.txt", b"x y")})
    assert res.json()["visibility"] == "internal"


async def test_cross_tenant_retrieval_and_document_access(
    client: AsyncClient, admin: dict[str, str], globex: dict[str, str], worker: Worker
) -> None:
    doc = await indexed(client, admin, worker)
    found = await search(client, globex, QUESTION, document_ids=[doc])
    assert found["results"] == [] and found["citations"] == []
    assert (await search(client, globex, QUESTION))["results"] == []
    assert (await client.get("/api/v1/documents", headers=globex)).json() == []
    base = f"/api/v1/documents/{doc}"
    assert (await client.get(base, headers=globex)).status_code == 404
    assert (await client.delete(base, headers=globex)).status_code == 404
    assert (await client.post(f"{base}/reindex", headers=globex)).status_code == 404
    assert (await new_version(client, globex, doc, RETURNS_V2)).status_code == 404
    res = await client.patch(base, headers=globex, json={"visibility": "internal"})
    assert res.status_code == 404
    spoof = {**globex, "X-Tenant-Id": admin["X-Tenant-Id"]}
    res = await client.post("/api/v1/knowledge/search", headers=spoof, json={"query": QUESTION})
    assert res.status_code == 403


async def test_roles(client: AsyncClient, admin: dict[str, str], worker: Worker) -> None:
    doc = await indexed(client, admin, worker)
    operator = await login(client, "operator@acme.example", "acme")
    assert (await search(client, operator, QUESTION))["sufficient"]
    assert (await client.get(f"/api/v1/documents/{doc}", headers=operator)).status_code == 200
    assert (await upload(client, operator, data=b"z")).status_code == 403
    assert (await client.delete(f"/api/v1/documents/{doc}", headers=operator)).status_code == 403
    manager = await login(client, "manager@acme.example", "acme")
    assert (await upload(client, manager, data=b"by manager")).status_code == 201
    shopper = await customer(client)
    for headers in [shopper, {}]:
        res = await client.post(
            "/api/v1/knowledge/search", headers=headers, json={"query": QUESTION}
        )
        assert res.status_code == 401


async def test_database_enforces_tenant_boundaries(
    client: AsyncClient, admin: dict[str, str], worker: Worker, worker_engine: AsyncEngine,
    owner: AsyncEngine,
) -> None:  # fmt: skip
    await indexed(client, admin, worker)
    doc, version = (await sql(owner, "SELECT document_id, version_id FROM chunks LIMIT 1"))[0]
    # Without tenant context both restricted roles see nothing.
    app = create_async_engine(APP_URL)
    for engine in [app, worker_engine]:
        for table in ["documents", "document_versions", "chunks", "jobs"]:
            assert (await sql(engine, f"SELECT count(*) FROM {table}"))[0][0] == 0
    # Composite FK: tenant B cannot attach a row to tenant A's document, even though
    # foreign-key checks themselves bypass RLS.
    other = await tenant_id(owner, "globex")
    with pytest.raises(DBAPIError, match="foreign key"):
        async with worker_engine.begin() as conn:
            await conn.execute(
                text(
                    "SELECT set_config('app.tenant_id', :t, true), "
                    "set_config('app.audience', 'staff', true)"
                ),
                {"t": str(other)},
            )
            await conn.execute(
                text(
                    "INSERT INTO chunks (id, tenant_id, document_id, version_id, version_number,"
                    " visibility, ordinal, heading, section_path, content, token_count,"
                    " embedding, embedding_model) VALUES (:id, :t, :d, :v, 1, 'public', 9, '',"
                    " '', 'x', 1, CAST(:e AS vector), 'm')"
                ),
                {"id": uuid4(), "t": other, "d": doc, "v": version,
                 "e": str(HashEmbedder().embed_query("x"))},
            )  # fmt: skip
    # Chunk visibility cannot drift from the document's.
    with pytest.raises(DBAPIError, match="foreign key"):
        await sql(owner, "UPDATE chunks SET visibility = 'internal'")
    await app.dispose()


@pytest.mark.parametrize(
    "statement",
    ["SELECT 1 FROM users", "SELECT 1 FROM tenants", "SELECT 1 FROM memberships",
     "SELECT 1 FROM customers", "SELECT 1 FROM customer_sessions",
     "SELECT 1 FROM conversations", "SELECT 1 FROM messages", "SELECT 1 FROM audit_log",
     "DELETE FROM documents", "UPDATE documents SET visibility = 'public'",
     "UPDATE document_versions SET content = NULL", "UPDATE jobs SET tenant_id = tenant_id",
     "INSERT INTO jobs (id) VALUES (gen_random_uuid())", "CREATE TABLE nope (x int)"],
)  # fmt: skip
async def test_worker_role_is_least_privilege(worker_engine: AsyncEngine, statement: str) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        await sql(worker_engine, statement)


async def test_role_safety(worker_engine: AsyncEngine, owner: AsyncEngine) -> None:
    await assert_safe_db_role(worker_engine)
    with pytest.raises(RuntimeError):
        await assert_safe_db_role(owner)
    app = create_async_engine(APP_URL)
    for statement in ["SELECT * FROM claim_job('x', 60)", "INSERT INTO chunks DEFAULT VALUES"]:
        with pytest.raises(DBAPIError, match="permission denied"):
            await sql(app, statement)
    await app.dispose()


# --- uploads --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "data"), [("x.exe", b"MZ"), ("../x.md", b"hi"), ("x.pdf", b"hello"), ("x.md", b"")]
)
async def test_api_rejects_bad_uploads(
    client: AsyncClient, admin: dict[str, str], name: str, data: bytes
) -> None:
    res = await upload(client, admin, data=data, name=name)
    assert res.status_code == 422, res.text


async def test_api_rejects_oversized_uploads(
    client: AsyncClient, admin: dict[str, str], owner: AsyncEngine
) -> None:
    limit = KnowledgeSettings().max_upload_bytes
    # Over the file limit but inside the multipart allowance, then far over the body limit.
    assert (await upload(client, admin, data=b"a" * (limit + 1))).status_code == 422
    assert (await upload(client, admin, data=b"a" * (limit + 200_000))).status_code == 413

    async def endless() -> AsyncIterator[bytes]:  # no Content-Length header
        for _ in range(100):
            yield b"a" * 100_000

    res = await client.post(
        "/api/v1/documents", headers={**admin, "Content-Type": "multipart/form-data; boundary=x"},
        content=endless(),
    )  # fmt: skip
    assert res.status_code == 413
    assert (await sql(owner, "SELECT count(*) FROM documents"))[0][0] == 0


async def test_bad_tags_are_rejected(client: AsyncClient, admin: dict[str, str]) -> None:
    assert (await upload(client, admin, tags="ok,<script>")).status_code == 422


# --- deduplication, versioning, deletion ----------------------------------------------------


async def test_duplicate_ingestion(
    client: AsyncClient, admin: dict[str, str], globex: dict[str, str]
) -> None:
    first = await upload(client, admin)
    again = await upload(client, admin, name="renamed.md", visibility="internal")
    assert again.status_code == 409 and again.json()["document_id"] == first.json()["id"]
    assert (await new_version(client, admin, first.json()["id"], RETURNS)).status_code == 409
    assert (await upload(client, globex)).status_code == 201  # dedupe is per tenant


async def test_concurrent_identical_uploads_create_one_document(
    client: AsyncClient, admin: dict[str, str], owner: AsyncEngine
) -> None:
    results = await asyncio.gather(*[upload(client, admin) for _ in range(4)])
    assert sorted(r.status_code for r in results) == [201, 409, 409, 409]
    assert (await sql(owner, "SELECT count(*) FROM documents"))[0][0] == 1


async def test_new_version_replaces_old_chunks_atomically(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine
) -> None:
    doc = await indexed(client, admin, worker)
    assert (await new_version(client, admin, doc, RETURNS_V2)).status_code == 201
    assert any("30 days" in c for c in await contents(owner))  # v1 serves until v2 is ready
    assert await worker.run_once() == "ready"
    assert all("30 days" not in c for c in await contents(owner))
    found = await search(client, admin, QUESTION)
    assert found["citations"][0]["version"] == 2 and "45 days" in found["citations"][0]["snippet"]
    detail = await get(client, admin, doc)
    assert [(v["version"], v["status"]) for v in detail["versions"]] == [
        (2, "ready"), (1, "superseded"),
    ]  # fmt: skip
    # Superseded content is no longer a duplicate, so reverting is possible.
    assert (await new_version(client, admin, doc, RETURNS)).status_code == 201


async def test_failed_new_version_keeps_the_old_one_searchable(
    client: AsyncClient, admin: dict[str, str], worker: Worker
) -> None:
    res = await upload(client, admin, data=b"q,a\nreturns,thirty\n", name="f.csv")
    doc = res.json()["id"]
    assert await worker.run_once() == "ready"
    res = await client.post(
        f"/api/v1/documents/{doc}/versions", headers=admin,
        files={"file": ("f.csv", b"q,a\nbroken\n")},
    )  # fmt: skip
    assert res.status_code == 201
    assert await worker.run_once() == "failed"  # permanent: no retry
    detail = await get(client, admin, doc)
    assert detail["searchable_version"] == 1 and detail["latest"]["status"] == "failed"
    assert "expected 2" in detail["latest"]["error"] and detail["job"]["attempts"] == 1
    assert (await search(client, admin, "returns thirty"))["sufficient"]


async def test_older_version_finishing_last_cannot_overwrite_newer(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine
) -> None:
    doc = await indexed(client, admin, worker)
    await new_version(client, admin, doc, RETURNS_V2)
    await new_version(client, admin, doc, RETURNS.replace(b"30", b"60"))
    older, newer = await worker.claim(), await worker.claim()
    assert older and newer
    assert await worker.process(newer) == "ready"
    assert await worker.process(older) == "superseded"
    assert any("60 days" in c for c in await contents(owner))
    assert all("45 days" not in c for c in await contents(owner))


async def test_reindex_replaces_chunks_without_downtime(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine
) -> None:
    doc = await indexed(client, admin, worker)
    before = {r[0] for r in await sql(owner, "SELECT id FROM chunks")}
    url = f"/api/v1/documents/{doc}/reindex"
    assert (await client.post(url, headers=admin)).status_code == 202
    assert (await client.post(url, headers=admin)).status_code == 409  # already queued
    assert (await get(client, admin, doc))["latest"]["status"] == "ready"
    assert (await search(client, admin, QUESTION))["sufficient"]
    assert await worker.run_once() == "ready"
    after = {r[0] for r in await sql(owner, "SELECT id FROM chunks")}
    assert after and not before & after


async def test_delete_removes_everything_searchable(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine
) -> None:
    doc = await indexed(client, admin, worker)
    await new_version(client, admin, doc, RETURNS_V2)  # leaves a queued job
    assert (await client.delete(f"/api/v1/documents/{doc}", headers=admin)).status_code == 204
    assert await contents(owner) == []
    assert (await search(client, admin, QUESTION))["results"] == []
    assert await sql(owner, "SELECT count(*) FROM document_versions WHERE content IS NOT NULL") == [
        (0,)
    ]
    assert await worker.run_once() is None  # job was cancelled
    assert (await client.get(f"/api/v1/documents/{doc}", headers=admin)).status_code == 404
    assert (await upload(client, admin)).status_code == 201  # re-upload allowed


# --- worker failures ------------------------------------------------------------------------


async def test_delete_during_processing_publishes_nothing(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine
) -> None:
    doc = (await upload(client, admin)).json()["id"]
    job = await worker.claim()
    assert job
    drafts, vectors = await worker.build(job)
    assert (await client.delete(f"/api/v1/documents/{doc}", headers=admin)).status_code == 204
    with pytest.raises(LeaseLost):
        await worker.publish(job, drafts, vectors)
    assert await worker.process(job) == "abandoned"
    assert await contents(owner) == []


async def test_transient_errors_retry_with_backoff_then_fail(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    doc = (await upload(client, admin)).json()["id"]

    def boom(*_: Any) -> Any:
        raise ConnectionError("secret document text must not be stored")

    monkeypatch.setattr(worker_module, "embed_chunks", boom)
    assert await worker.run_once() == "retry"
    assert await worker.run_once() is None  # backing off
    assert (await get(client, admin, doc))["latest"]["status"] == "queued"
    for expected in ["retry", "failed"]:
        await make_due(owner)
        assert await worker.run_once() == expected
    await make_due(owner)
    assert await worker.run_once() is None  # bounded
    detail = await get(client, admin, doc)
    assert detail["job"]["attempts"] == 3 and detail["latest"]["status"] == "failed"
    assert detail["latest"]["error"] == "Temporary processing error (ConnectionError)"
    # An operator can try again once the cause is fixed.
    monkeypatch.undo()
    assert (await client.post(f"/api/v1/documents/{doc}/reindex", headers=admin)).status_code == 202
    assert await worker.run_once() == "ready"


async def test_crash_during_publish_keeps_old_chunks(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    doc = await indexed(client, admin, worker)
    await new_version(client, admin, doc, RETURNS_V2)

    def boom(*_: Any) -> Any:  # raises after the old chunks were deleted in the transaction
        raise RuntimeError("crash")

    monkeypatch.setattr(worker_module, "build_chunk_rows", boom)
    assert await worker.run_once() == "retry"
    assert any("30 days" in c for c in await contents(owner))


async def test_abandoned_job_is_recovered_and_zombie_is_fenced(
    client: AsyncClient, admin: dict[str, str], worker: Worker, worker_engine: AsyncEngine,
    owner: AsyncEngine,
) -> None:  # fmt: skip
    await upload(client, admin)
    zombie_job = await worker.claim()
    assert zombie_job
    drafts, vectors = await worker.build(zombie_job)
    rescuer = Worker(worker_engine, WorkerSettings(), HashEmbedder(), "worker-b")
    assert await rescuer.claim() is None  # lease still valid
    await expire_lease(owner)
    job = await rescuer.claim()
    assert job and job.id == zombie_job.id and job.attempts == 2
    with pytest.raises(LeaseLost):
        await worker.publish(zombie_job, drafts, vectors)
    with pytest.raises(LeaseLost):
        await worker.fail(zombie_job, "late", retryable=True)
    assert await rescuer.process(job) == "ready"


async def test_repeatedly_abandoned_job_ends_failed(
    client: AsyncClient, admin: dict[str, str], worker: Worker, owner: AsyncEngine
) -> None:
    doc = (await upload(client, admin)).json()["id"]
    for _ in range(3):
        job = await worker.claim()
        assert job
        await worker.build(job)  # marks the version "processing", then "crashes"
        await expire_lease(owner)
    assert await worker.claim() is None
    detail = await get(client, admin, doc)
    assert detail["job"]["status"] == "failed" and detail["latest"]["status"] == "failed"
    assert "stopped responding" in detail["latest"]["error"]


async def test_concurrent_workers_never_share_a_job(
    client: AsyncClient, admin: dict[str, str], worker_engine: AsyncEngine
) -> None:
    for i in range(3):
        await upload(client, admin, data=f"document {i}".encode())
    workers = [Worker(worker_engine, WorkerSettings(), HashEmbedder(), f"w{i}") for i in range(6)]
    claimed = [j for j in await asyncio.gather(*[w.claim() for w in workers]) if j]
    assert len(claimed) == 3 and len({j.id for j in claimed}) == 3


async def test_heartbeat_renews_the_lease(
    client: AsyncClient, admin: dict[str, str], worker_engine: AsyncEngine, owner: AsyncEngine
) -> None:
    await upload(client, admin)
    fast = Worker(worker_engine, WorkerSettings(job_lease_seconds=3), HashEmbedder(), "hb")
    job = await fast.claim()
    assert job
    await expire_lease(owner)
    lost = asyncio.Event()
    task = asyncio.create_task(fast._heartbeat(job, lost))
    await asyncio.sleep(1.5)
    age = "SELECT extract(epoch FROM clock_timestamp() - locked_at) < 3 FROM jobs"
    assert (await sql(owner, age))[0][0] is True
    await sql(owner, "UPDATE jobs SET status = 'cancelled'")
    await asyncio.wait_for(lost.wait(), 3)
    await task


# --- evaluation -----------------------------------------------------------------------------


async def test_retrieval_eval_runs_leaks_nothing_and_cleans_up(owner: AsyncEngine) -> None:
    """Hash embeddings: this checks the harness and the SQL, NOT model quality."""
    report = await evaluate(OWNER_URL, APP_URL, KnowledgeSettings())
    assert report["simulated_embeddings"] is True
    assert report["internal_chunks_returned_to_public"] == 0
    assert set(report["modes"]) == {"vector", "keyword", "hybrid"}
    assert report["modes"]["keyword"]["recall@5"] >= 0.7  # keyword search is the real one
    assert await sql(owner, "SELECT count(*) FROM tenants") == [(2,)]
