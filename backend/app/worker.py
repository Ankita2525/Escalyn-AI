"""Background ingestion worker: claim a job, parse, chunk, embed, publish.

Run with `python -m app.worker`. It connects as `escalyn_worker`, a role that is subject to
row-level security and cannot read users, customers or conversations.

Safety properties:
- Claiming uses FOR UPDATE SKIP LOCKED, so two workers never get the same job.
- A heartbeat renews the lease; a crashed worker's job is recovered by the next claim.
- Before every write the worker re-checks that it still owns the job ("fencing"), so a slow
  worker that lost its lease, or whose document was deleted, publishes nothing.
"""

import asyncio
import contextlib
import os
import signal
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import structlog
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import undefer

from app.config import WorkerSettings
from app.db import assert_safe_db_role, set_context
from app.logging import configure_logging
from app.models import AuditLog, Chunk, Document, DocumentVersion, Job
from app.modules.knowledge.chunker import ChunkDraft, chunk_blocks
from app.modules.knowledge.embeddings import Embedder, get_embedder
from app.modules.knowledge.indexing import build_chunk_rows, embed_chunks
from app.modules.knowledge.parsers import ParseError, parse_isolated

log = structlog.get_logger()
Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    tenant_id: UUID
    document_id: UUID
    version_id: UUID
    attempts: int
    max_attempts: int


class LeaseLost(Exception):
    """The job was cancelled or reassigned. This worker must not write anything."""


def backoff_seconds(attempts: int) -> int:
    return int(min(5 * 2 ** (attempts - 1), 300))


class Worker:
    def __init__(
        self,
        engine: AsyncEngine,
        settings: WorkerSettings,
        embedder: Embedder,
        worker_id: str | None = None,
    ) -> None:
        self.sessions: Sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.settings = settings
        self.embedder = embedder
        self.id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex[:6]}"

    async def claim(self) -> ClaimedJob | None:
        async with self.sessions() as db, db.begin():
            row = (
                await db.execute(
                    text("SELECT * FROM claim_job(:worker, :lease)"),
                    {"worker": self.id, "lease": self.settings.job_lease_seconds},
                )
            ).first()
        return ClaimedJob(*row) if row else None

    @asynccontextmanager
    async def _tenant_tx(self, job: ClaimedJob) -> AsyncIterator[AsyncSession]:
        async with self.sessions() as db, db.begin():
            await set_context(db, tenant_id=job.tenant_id, audience="staff")
            yield db

    async def _fence(self, db: AsyncSession, job: ClaimedJob) -> Document:
        """Lock document, then job (same order as the API), and prove we still own the job."""
        document = await db.scalar(
            select(Document)
            .where(Document.tenant_id == job.tenant_id, Document.id == job.document_id)
            # Column-level grant: the worker may only update these two, enough for FOR UPDATE.
            .with_for_update()
        )
        owned = await db.scalar(
            select(Job.id)
            .where(Job.id == job.id, Job.status == "running", Job.locked_by == self.id)
            .with_for_update()
        )
        if document is None or document.deleted_at is not None or owned is None:
            raise LeaseLost
        return document

    async def _heartbeat(self, job: ClaimedJob, lost: asyncio.Event) -> None:
        interval = max(self.settings.job_lease_seconds / 3, 1)
        while True:
            await asyncio.sleep(interval)
            try:
                async with self._tenant_tx(job) as db:
                    alive = await db.scalar(
                        update(Job)
                        .where(Job.id == job.id, Job.status == "running", Job.locked_by == self.id)
                        .values(locked_at=text("clock_timestamp()"))
                        .returning(Job.id)
                    )
            except Exception:
                log.warning("heartbeat_failed", job_id=str(job.id))
                continue
            if alive is None:
                lost.set()
                return

    async def _load(self, job: ClaimedJob) -> tuple[str, str, bytes, int]:
        async with self._tenant_tx(job) as db:
            document = await self._fence(db, job)
            version = await db.scalar(
                select(DocumentVersion)
                .options(undefer(DocumentVersion.content))
                .where(DocumentVersion.id == job.version_id)
            )
            if version is None or version.content is None:
                raise LeaseLost
            if document.current_version_id != version.id:  # a re-index stays "ready"
                version.status, version.error = "processing", None
            return document.title, document.source_type, version.content, version.version

    async def build(self, job: ClaimedJob) -> tuple[list[ChunkDraft], list[list[float]]]:
        title, source_type, data, _ = await self._load(job)
        blocks = await asyncio.to_thread(
            parse_isolated, source_type, data, self.settings.parse_timeout_seconds
        )
        drafts = chunk_blocks(blocks)
        vectors = await asyncio.to_thread(embed_chunks, self.embedder, title, drafts)
        return drafts, vectors

    async def publish(
        self, job: ClaimedJob, drafts: list[ChunkDraft], vectors: list[list[float]]
    ) -> str:
        """Swap old chunks for new ones atomically: readers see all-old or all-new."""
        async with self._tenant_tx(job) as db:
            document = await self._fence(db, job)
            version = await db.get_one(DocumentVersion, job.version_id)
            current = (
                await db.get(DocumentVersion, document.current_version_id)
                if document.current_version_id
                else None
            )
            now = datetime.now(UTC)
            if current is not None and current.version > version.version:
                outcome = "superseded"  # a newer upload finished first
                version.status = "superseded"
            else:
                outcome = "ready"
                await db.execute(
                    delete(Chunk).where(
                        Chunk.tenant_id == job.tenant_id, Chunk.document_id == document.id
                    )
                )
                db.add_all(build_chunk_rows(document, version, drafts, vectors, self.embedder.name))
                if current is not None and current.id != version.id:
                    current.status, current.chunk_count = "superseded", 0
                version.status, version.error = "ready", None
                version.chunk_count, version.indexed_at = len(drafts), now
                document.current_version_id, document.updated_at = version.id, now
                db.add(
                    AuditLog(
                        tenant_id=job.tenant_id,
                        actor_type="system",
                        actor_id="ingestion-worker",
                        action="document.indexed",
                        target=str(document.id),
                        detail={"version": version.version, "chunks": len(drafts)},
                    )
                )
            await db.flush()
            await db.execute(
                update(Job)
                .where(Job.id == job.id)
                .values(
                    status="succeeded",
                    finished_at=now,
                    locked_at=None,
                    locked_by=None,
                    last_error=None,
                )
            )
        return outcome

    async def fail(self, job: ClaimedJob, message: str, *, retryable: bool) -> str:
        retry = retryable and job.attempts < job.max_attempts
        async with self._tenant_tx(job) as db:
            document = await self._fence(db, job)
            version = await db.get_one(DocumentVersion, job.version_id)
            if document.current_version_id != version.id:  # keep a live version "ready"
                version.status = "queued" if retry else "failed"
                version.error = None if retry else message
            now = datetime.now(UTC)
            await db.flush()
            await db.execute(
                update(Job)
                .where(Job.id == job.id)
                .values(
                    status="queued" if retry else "failed",
                    run_after=now + timedelta(seconds=backoff_seconds(job.attempts)),
                    finished_at=None if retry else now,
                    last_error=message,
                    locked_at=None,
                    locked_by=None,
                )
            )
        return "retry" if retry else "failed"

    async def process(self, job: ClaimedJob) -> str:
        lost = asyncio.Event()
        heartbeat = asyncio.create_task(self._heartbeat(job, lost))
        try:
            try:
                async with asyncio.timeout(self.settings.job_timeout_seconds):
                    drafts, vectors = await self.build(job)
                if lost.is_set():
                    raise LeaseLost
                return await self.publish(job, drafts, vectors)
            except LeaseLost:
                raise
            except ParseError as exc:
                return await self.fail(job, str(exc), retryable=False)
            except Exception as exc:
                log.exception("ingest_error", job_id=str(job.id))
                # Only the type: exception text may contain document content.
                return await self.fail(
                    job, f"Temporary processing error ({type(exc).__name__})", retryable=True
                )
        except LeaseLost:
            return "abandoned"
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat

    async def run_once(self) -> str | None:
        job = await self.claim()
        if job is None:
            return None
        outcome = await self.process(job)
        log.info("job_done", job_id=str(job.id), attempt=job.attempts, outcome=outcome)
        return outcome

    async def purge_checkpoints(self) -> int:
        """Delete LangGraph checkpoints past retention. The database function can only
        delete; this role cannot read any checkpoint."""
        return await purge_checkpoints(self.sessions, self.settings)

    async def run_forever(self, stop: asyncio.Event) -> None:
        next_purge = 0.0
        while not stop.is_set():
            if asyncio.get_running_loop().time() >= next_purge:
                next_purge = (
                    asyncio.get_running_loop().time() + self.settings.purge_interval_seconds
                )
                try:
                    if removed := await self.purge_checkpoints():
                        log.info("checkpoints_purged", threads=removed)
                except Exception:
                    log.warning("checkpoint_purge_failed")
            try:
                busy = await self.run_once() is not None
            except Exception:
                # e.g. database restart. The lease recovers any job we held.
                log.exception("worker_loop_error")
                busy = False
            if not busy:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), self.settings.worker_poll_seconds)


async def purge_checkpoints(sessions: Sessions, settings: WorkerSettings) -> int:
    total = 0
    while True:
        async with sessions() as db, db.begin():
            removed = int(
                await db.scalar(
                    text(
                        "SELECT purge_checkpoints(make_interval(hours => :done), "
                        "make_interval(hours => :stale), 500)"
                    ),
                    {
                        "done": settings.checkpoint_retention_hours,
                        "stale": settings.checkpoint_stale_hours,
                    },
                )
                or 0
            )
        total += removed
        if removed < 500:
            return total


async def purge_once() -> None:
    settings = WorkerSettings()
    engine = create_async_engine(settings.worker_database_url)
    await assert_safe_db_role(engine)
    removed = await purge_checkpoints(async_sessionmaker(engine), settings)
    print(f"Purged checkpoints for {removed} thread(s).")  # noqa: T201
    await engine.dispose()


async def main() -> None:
    settings = WorkerSettings()
    configure_logging(settings.log_level)
    engine = create_async_engine(settings.worker_database_url, pool_pre_ping=True)
    await assert_safe_db_role(engine)
    embedder = await asyncio.to_thread(get_embedder, settings)  # fail fast if model missing
    worker = Worker(engine, settings, embedder)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stop.set)
    log.info("worker_started", worker_id=worker.id, embedding_model=embedder.name)
    await worker.run_forever(stop)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(purge_once() if "--purge-checkpoints" in sys.argv else main())
