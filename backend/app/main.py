import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.v1 import (
    actions,
    analytics,
    approvals,
    conversations,
    crawl,
    inbox,
    knowledge,
    mcp,
    public,
    stream,
    system,
    tenancy,
    voice,
    widget,
)
from app.config import Settings, get_settings
from app.db import assert_safe_db_role, get_engine, get_sessionmaker
from app.errors import install_error_handlers, problem
from app.limits import BodyLimitMiddleware
from app.logging import configure_logging
from app.modules.agents.llm import build_provider
from app.modules.agents.llm.base import LLMProvider
from app.modules.agents.runtime import Runtime
from app.modules.events.stream import StreamLimiter
from app.modules.integrations.commerce import HttpCommerceAdapter
from app.modules.knowledge.embeddings import get_embedder
from app.modules.voice.client import SpeechClient
from app.modules.voice.limits import VoiceLimiter


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    await assert_safe_db_role()
    yield
    await get_engine().dispose()


def create_app(settings: Settings | None = None, llm: LLMProvider | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.assert_embedder_allowed()
    configure_logging(settings.log_level)
    log = structlog.get_logger()
    production = settings.env == "production"
    app = FastAPI(
        title="Escalyn AI API",
        version="2.0.0",
        lifespan=lifespan,
        docs_url=None if production else "/docs",
        openapi_url=None if production else "/openapi.json",
    )
    app.dependency_overrides[get_settings] = lambda: settings
    install_error_handlers(app)
    app.state.runtime = Runtime(
        settings=settings,
        provider=llm or build_provider(settings),  # `llm` is injected by tests only
        sessions=get_sessionmaker(),
        embedder=lambda: get_embedder(settings),
        commerce=HttpCommerceAdapter(
            settings.commerce_base_url,
            settings.sandbox_service_secret.get_secret_value(),
            settings.commerce_timeout_seconds,
            settings.commerce_connect_timeout_seconds,
        ),
    )

    app.state.streams = StreamLimiter()
    # Phase 8C voice: the internal speech service, and per-session/tenant voice limits.
    app.state.speech = SpeechClient(settings.speech_rpc_url)
    app.state.voice_limiter = VoiceLimiter(
        settings.voice_stt_per_session_per_minute,
        settings.voice_stt_per_tenant_per_minute,
        settings.voice_tenant_concurrent,
    )
    app.state.tts_limiter = VoiceLimiter(
        settings.voice_tts_per_session_per_minute,
        settings.voice_tts_per_tenant_per_minute,
        settings.voice_tenant_concurrent,
    )

    @app.middleware("http")
    async def request_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled_error", path=request.url.path)
            response = problem(500, "Internal server error")
        # Path only: no query string, headers or bodies.
        log.info(
            "request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    app.add_middleware(BodyLimitMiddleware, max_upload_bytes=settings.max_upload_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Tenant-Id"],
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", response_model=None)
    async def readyz() -> dict[str, str] | Response:
        try:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception:
            log.exception("not_ready")
            return problem(503, "Database unavailable")
        return {"status": "ready"}

    app.include_router(tenancy.router, prefix="/api/v1")
    app.include_router(public.router, prefix="/api/v1")
    app.include_router(knowledge.router, prefix="/api/v1")
    app.include_router(conversations.router, prefix="/api/v1")
    app.include_router(actions.public_router, prefix="/api/v1")
    app.include_router(actions.router, prefix="/api/v1")
    for module in (stream, widget, inbox, approvals, analytics, system, mcp, crawl, voice):
        app.include_router(module.router, prefix="/api/v1")
    if not production:  # sandbox inbox and failure injection: demo tools only
        app.include_router(actions.sandbox_router, prefix="/api/v1")
    if settings.auth_mode == "dev":
        app.include_router(tenancy.dev_router, prefix="/api/v1")
    return app
