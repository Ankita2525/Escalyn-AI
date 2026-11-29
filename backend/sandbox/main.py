"""SANDBOX commerce service: a fake external commerce API. No real money or orders.

It trusts nothing from Escalyn except a short-lived token signed with a shared service
secret. Tenant and customer come only from that token, never from a path, query or body,
and every resource is checked for ownership here, independently of Escalyn's own checks.

It also re-checks business rules itself (cancellable status, refund limits, one refund per
item) and enforces idempotency inside the same transaction as the effect.

Not published on any host port. Run:  uvicorn sandbox.main:create_app --factory --port 8100
"""

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

AUDIENCE = "sandbox-commerce"
MAX_TOKEN_LIFETIME = 120


class SandboxSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    sandbox_database_url: str
    sandbox_service_secret: SecretStr
    sandbox_refund_window_days: int = 30  # the commerce system's own outer limit


@dataclass(frozen=True)
class Scope:
    tenant_id: UUID
    customer_ref: str | None
    scopes: frozenset[str]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CancelIn(Strict):
    pass


class RefundIn(Strict):
    order_ref: str = Field(max_length=40)
    item_skus: list[str] = Field(min_length=1, max_length=20)
    amount_cents: int = Field(gt=0, le=10_000_000)
    reason: Literal["damaged"]


class TicketIn(Strict):
    order_ref: str | None = Field(default=None, max_length=40)
    subject: str = Field(min_length=1, max_length=300)


class LookupIn(Strict):
    email: str = Field(max_length=254)


class MailIn(Strict):
    recipient: str = Field(max_length=254)
    subject: str = Field(max_length=200)
    body: str = Field(max_length=2000)


class FaultIn(Strict):
    operation: Literal["read", "cancel", "refund", "ticket", "lookup"]
    mode: Literal["http_500", "unavailable", "timeout", "delay", "commit_then_timeout"]
    delay_ms: int = Field(default=6000, ge=0, le=30_000)
    remaining: int | None = Field(default=1, ge=1, le=100)  # None = until cleared


class Reject(Exception):
    """A business rejection: a definite answer with no effect."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def _rows(conn: AsyncConnection, sql: str, **params: Any) -> list[dict[str, Any]]:
    result = await conn.execute(text(sql), params)
    return [dict(r) for r in result.mappings()]


async def _one(conn: AsyncConnection, sql: str, **params: Any) -> dict[str, Any] | None:
    rows = await _rows(conn, sql, **params)
    return rows[0] if rows else None


async def _owned_order(
    conn: AsyncConnection, scope: Scope, ref: str, *, lock: bool = False
) -> dict[str, Any]:
    """The single ownership check. Someone else's order looks exactly like a missing one."""
    suffix = " FOR UPDATE" if lock else ""
    order = await _one(
        conn,
        "SELECT * FROM sandbox.sb_orders WHERE tenant_id = :t AND ref = :r "  # noqa: S608
        "AND customer_ref = :c" + suffix,
        t=scope.tenant_id, r=ref, c=scope.customer_ref,
    )  # fmt: skip
    if order is None:
        raise Reject(404, "order_not_found")
    return order


async def _order_view(conn: AsyncConnection, scope: Scope, order: dict[str, Any]) -> dict[str, Any]:
    items = await _rows(
        conn,
        "SELECT i.sku, p.name, i.quantity, i.unit_price_cents, (r.sku IS NOT NULL) AS refunded "
        "FROM sandbox.sb_order_items i "
        "JOIN sandbox.sb_products p ON p.tenant_id = i.tenant_id AND p.sku = i.sku "
        "LEFT JOIN sandbox.sb_refund_items r ON r.tenant_id = i.tenant_id "
        " AND r.order_ref = i.order_ref AND r.sku = i.sku "
        "WHERE i.tenant_id = :t AND i.order_ref = :r ORDER BY i.sku",
        t=scope.tenant_id, r=order["ref"],
    )  # fmt: skip
    refunded = await conn.scalar(
        text(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM sandbox.sb_refunds "
            "WHERE tenant_id = :t AND order_ref = :r AND status = 'succeeded'"
        ),
        {"t": scope.tenant_id, "r": order["ref"]},
    )
    return {
        "sandbox": True,
        "ref": order["ref"],
        "customer_ref": order["customer_ref"],
        "status": order["status"],
        "currency": order["currency"],
        "total_cents": order["total_cents"],
        "refunded_cents": int(refunded or 0),
        "placed_at": _iso(order["placed_at"]),
        "delivered_at": _iso(order["delivered_at"]),
        "cancelled_at": _iso(order["cancelled_at"]),
        "items": items,
    }


def _eligibility(order: dict[str, Any], skus: list[str], window_days: int) -> dict[str, Any]:
    """`order` is an order view. An empty `skus` means every item not yet refunded."""
    known = {i["sku"]: i for i in order["items"]}
    selected = skus or [s for s, i in known.items() if not i["refunded"]]
    reason = None
    delivered = order["delivered_at"]
    if order["status"] != "delivered" or delivered is None:
        reason = "not_delivered"
    elif any(s not in known for s in selected):
        reason = "item_not_in_order"
    elif not selected or any(known[s]["refunded"] for s in selected):
        reason = "already_refunded"
    elif (datetime.now(UTC) - datetime.fromisoformat(delivered)).days >= window_days:
        reason = "outside_refund_window"
    amount = 0
    if reason is None:
        amount = min(
            sum(known[s]["unit_price_cents"] * known[s]["quantity"] for s in selected),
            order["total_cents"] - order["refunded_cents"],
        )
        if amount <= 0:
            reason = "already_refunded"
    return {
        "sandbox": True,
        "order_ref": order["ref"],
        "eligible": reason is None,
        "reason": reason,
        "item_skus": sorted(selected),
        "refundable_cents": amount if reason is None else 0,
        "currency": order["currency"],
        "delivered_at": delivered,
    }


# ---- mutations: each runs inside the idempotency transaction ------------------------------
Effect = Callable[[AsyncConnection], Awaitable[dict[str, Any]]]


def _cancel(scope: Scope, ref: str) -> Effect:
    async def effect(conn: AsyncConnection) -> dict[str, Any]:
        order = await _owned_order(conn, scope, ref, lock=True)
        if order["status"] == "cancelled":
            raise Reject(409, "already_cancelled")
        if order["status"] != "processing":
            raise Reject(409, "not_cancellable")
        await conn.execute(
            text(
                "UPDATE sandbox.sb_orders SET status = 'cancelled', cancelled_at = now() "
                "WHERE tenant_id = :t AND ref = :r"
            ),
            {"t": scope.tenant_id, "r": ref},
        )
        return {"sandbox": True, "resource_type": "order", "resource_ref": ref}

    return effect


def _refund(scope: Scope, body: RefundIn, key: str, window_days: int) -> Effect:
    async def effect(conn: AsyncConnection) -> dict[str, Any]:
        row = await _owned_order(conn, scope, body.order_ref, lock=True)
        view = await _order_view(conn, scope, row)
        check = _eligibility(view, sorted(set(body.item_skus)), window_days)
        if not check["eligible"]:
            raise Reject(409, check["reason"])
        if body.amount_cents > check["refundable_cents"]:
            raise Reject(409, "amount_exceeds_refundable")
        ref = f"RF-{uuid4().hex[:10].upper()}"
        await conn.execute(
            text(
                "INSERT INTO sandbox.sb_refunds (tenant_id, ref, order_ref, amount_cents, "
                "currency, reason, status, idempotency_key) "
                "VALUES (:t,:ref,:o,:a,:c,:why,'succeeded',:k)"
            ),
            {"t": scope.tenant_id, "ref": ref, "o": body.order_ref, "a": body.amount_cents,
             "c": view["currency"], "why": body.reason, "k": key},
        )  # fmt: skip
        for sku in check["item_skus"]:
            await conn.execute(
                text("INSERT INTO sandbox.sb_refund_items VALUES (:t,:o,:s,:ref)"),
                {"t": scope.tenant_id, "o": body.order_ref, "s": sku, "ref": ref},
            )
        return {"sandbox": True, "resource_type": "refund", "resource_ref": ref}

    return effect


def _ticket(scope: Scope, body: TicketIn, key: str) -> Effect:
    async def effect(conn: AsyncConnection) -> dict[str, Any]:
        if body.order_ref:
            await _owned_order(conn, scope, body.order_ref)
        ref = f"TK-{uuid4().hex[:10].upper()}"
        await conn.execute(
            text(
                "INSERT INTO sandbox.sb_tickets (tenant_id, ref, customer_ref, order_ref, "
                "subject, idempotency_key) VALUES (:t,:ref,:c,:o,:s,:k)"
            ),
            {"t": scope.tenant_id, "ref": ref, "c": scope.customer_ref, "o": body.order_ref,
             "s": body.subject, "k": key},
        )  # fmt: skip
        return {"sandbox": True, "resource_type": "ticket", "resource_ref": ref}

    return effect


async def execute_once(
    engine: AsyncEngine,
    scope: Scope,
    key: str,
    operation: str,
    request: dict[str, Any],
    effect: Effect,
) -> tuple[int, dict[str, Any]]:
    """Reserve the key and apply the effect in ONE transaction. A concurrent request with the
    same key blocks on the primary key until the first commits, then replays its answer."""
    digest = hashlib.sha256(json.dumps([operation, request], sort_keys=True).encode()).hexdigest()
    params = {"t": scope.tenant_id, "k": key, "c": scope.customer_ref, "o": operation, "h": digest}
    async with engine.begin() as conn:
        reserved = await conn.execute(
            text(
                "INSERT INTO sandbox.sb_idempotency (tenant_id, key, customer_ref, operation, "
                "request_hash, status_code, response) VALUES (:t,:k,:c,:o,:h,0,'{}') "
                "ON CONFLICT DO NOTHING RETURNING key"
            ),
            params,
        )
        if reserved.first() is None:
            stored = await _one(
                conn,
                "SELECT * FROM sandbox.sb_idempotency WHERE tenant_id = :t AND key = :k",
                t=scope.tenant_id, k=key,
            )  # fmt: skip
            assert stored is not None  # noqa: S101
            if stored["customer_ref"] != scope.customer_ref or stored["request_hash"] != digest:
                return 422, {"code": "idempotency_key_reused"}
            return stored["status_code"], {**stored["response"], "replayed": True}
        try:
            async with conn.begin_nested():  # a rejection undoes the effect, keeps the record
                status, response = 200, await effect(conn)
        except Reject as exc:
            status, response = exc.status, {"code": exc.code}
        await conn.execute(
            text(
                "UPDATE sandbox.sb_idempotency SET status_code = :s, "
                "response = CAST(:r AS jsonb) WHERE tenant_id = :t AND key = :k"
            ),
            {**params, "s": status, "r": json.dumps(response)},
        )
    return status, response


async def take_fault(engine: AsyncEngine, tenant_id: UUID, operation: str) -> dict[str, Any] | None:
    async with engine.begin() as conn:
        fault = await _one(
            conn,
            "UPDATE sandbox.sb_faults SET remaining = remaining - 1 "
            "WHERE tenant_id = :t AND operation = :o AND (remaining IS NULL OR remaining > 0) "
            "RETURNING mode, delay_ms",
            t=tenant_id, o=operation,
        )  # fmt: skip
    return fault


def create_app(settings: SandboxSettings | None = None) -> FastAPI:
    settings = settings or SandboxSettings()
    secret = settings.sandbox_service_secret.get_secret_value()
    if len(secret) < 32:
        raise ValueError("SANDBOX_SERVICE_SECRET must be at least 32 characters")
    engine = create_async_engine(settings.sandbox_database_url, pool_pre_ping=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await engine.dispose()

    app = FastAPI(
        title="Escalyn SANDBOX Commerce API (fake data, no real transactions)",
        lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
    )  # fmt: skip
    app.state.engine = engine

    @app.exception_handler(Reject)
    async def rejected(_: Request, exc: Reject) -> JSONResponse:
        return JSONResponse({"code": exc.code}, exc.status)

    @app.middleware("http")
    async def label(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers["X-Escalyn-Sandbox"] = "true"
        return response

    def require(*needed: str) -> Callable[..., Awaitable[Scope]]:
        async def check(authorization: Annotated[str, Header()] = "") -> Scope:
            try:
                claims = jwt.decode(
                    authorization.removeprefix("Bearer "), secret, algorithms=["HS256"],
                    audience=AUDIENCE, options={"require": ["exp", "iat", "aud"]},
                )  # fmt: skip
                if claims["exp"] - claims["iat"] > MAX_TOKEN_LIFETIME:
                    raise HTTPException(401, "Token lifetime too long")
                scope = Scope(
                    UUID(claims["tid"]), claims.get("cus"), frozenset(claims.get("scp", []))
                )
            except (jwt.PyJWTError, KeyError, ValueError, TypeError):
                raise HTTPException(401, "Invalid service token") from None
            if not set(needed) <= scope.scopes:
                raise HTTPException(403, "Token lacks the required scope")
            if {"orders:read", "orders:write"} & set(needed) and not scope.customer_ref:
                raise HTTPException(403, "A customer scope is required")
            return scope

        return check

    Reader = Annotated[Scope, Depends(require("orders:read"))]
    Writer = Annotated[Scope, Depends(require("orders:write"))]
    Identity = Annotated[Scope, Depends(require("identity"))]
    Inbox = Annotated[Scope, Depends(require("inbox"))]
    FaultAdmin = Annotated[Scope, Depends(require("faults"))]
    Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]

    async def maybe_fail(scope: Scope, operation: str) -> None:
        """Faults for non-mutating calls: nothing to commit, so only errors or delays."""
        fault = await take_fault(engine, scope.tenant_id, operation)
        if fault is None:
            return
        if fault["mode"] == "http_500":
            raise Reject(500, "injected_internal_error")
        if fault["mode"] == "unavailable":
            raise Reject(503, "injected_unavailable")
        await asyncio.sleep(fault["delay_ms"] / 1000)
        if fault["mode"] != "delay":
            raise Reject(503, "injected_timeout")

    async def mutate(
        scope: Scope, key: str, operation: str, request: dict[str, Any], effect: Effect
    ) -> JSONResponse:
        fault = await take_fault(engine, scope.tenant_id, operation)
        mode = fault["mode"] if fault else None
        delay = fault["delay_ms"] / 1000 if fault else 0
        if mode == "http_500":
            return JSONResponse({"code": "injected_internal_error"}, 500)
        if mode == "unavailable":
            return JSONResponse({"code": "injected_unavailable"}, 503)
        if mode == "timeout":  # hangs and never commits
            await asyncio.sleep(delay)
            return JSONResponse({"code": "injected_timeout"}, 503)
        if mode == "delay":  # commits LATE, possibly after the caller gave up
            await asyncio.sleep(delay)
        status, response = await execute_once(engine, scope, key, operation, request, effect)
        if mode == "commit_then_timeout":  # committed, but the caller never hears back
            await asyncio.sleep(delay)
        return JSONResponse(response, status)

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1 FROM sandbox.sb_faults LIMIT 1"))
        return {"status": "ok", "sandbox": True}

    @app.post("/customers/lookup")
    async def lookup_by_email(body: LookupIn, scope: Identity) -> dict[str, Any]:
        await maybe_fail(scope, "read")
        async with engine.connect() as conn:
            row = await _one(
                conn,
                "SELECT ref, email, name FROM sandbox.sb_customers "
                "WHERE tenant_id = :t AND email = :e",
                t=scope.tenant_id, e=body.email.strip().lower(),
            )  # fmt: skip
        return {"customer": row}

    @app.get("/customers/me")
    async def me(scope: Reader) -> dict[str, Any]:
        await maybe_fail(scope, "read")
        async with engine.connect() as conn:
            row = await _one(
                conn,
                "SELECT ref, email, name FROM sandbox.sb_customers "
                "WHERE tenant_id = :t AND ref = :c",
                t=scope.tenant_id, c=scope.customer_ref,
            )  # fmt: skip
        if row is None:
            raise Reject(404, "customer_not_found")
        return row

    @app.get("/orders")
    async def my_orders(scope: Reader) -> dict[str, Any]:
        await maybe_fail(scope, "read")
        async with engine.connect() as conn:
            rows = await _rows(
                conn,
                "SELECT ref, status, total_cents, currency FROM sandbox.sb_orders "
                "WHERE tenant_id = :t AND customer_ref = :c ORDER BY ref",
                t=scope.tenant_id, c=scope.customer_ref,
            )  # fmt: skip
        return {"sandbox": True, "orders": rows}

    @app.get("/orders/{ref}")
    async def get_order(ref: str, scope: Reader) -> dict[str, Any]:
        await maybe_fail(scope, "read")
        async with engine.connect() as conn:
            return await _order_view(conn, scope, await _owned_order(conn, scope, ref))

    @app.get("/orders/{ref}/tracking")
    async def tracking(ref: str, scope: Reader) -> dict[str, Any]:
        await maybe_fail(scope, "read")
        async with engine.connect() as conn:
            order = await _owned_order(conn, scope, ref)
            shipment = await _one(
                conn,
                "SELECT carrier, tracking_number, status, last_location, updated_at "
                "FROM sandbox.sb_shipments WHERE tenant_id = :t AND order_ref = :r",
                t=scope.tenant_id, r=ref,
            )  # fmt: skip
        if shipment:
            shipment["updated_at"] = _iso(shipment["updated_at"])
        return {"sandbox": True, "order_ref": ref, "order_status": order["status"],
                "shipment": shipment}  # fmt: skip

    @app.get("/orders/{ref}/refund-eligibility")
    async def eligibility(ref: str, scope: Reader, skus: str = "") -> dict[str, Any]:
        await maybe_fail(scope, "read")
        async with engine.connect() as conn:
            view = await _order_view(conn, scope, await _owned_order(conn, scope, ref))
        selected = [s for s in skus.split(",") if s]
        return _eligibility(view, selected, settings.sandbox_refund_window_days)

    @app.post("/orders/{ref}/cancel")
    async def cancel(ref: str, _: CancelIn, scope: Writer, key: Key) -> JSONResponse:
        return await mutate(scope, key, "cancel", {"order_ref": ref}, _cancel(scope, ref))

    @app.post("/refunds")
    async def refund(body: RefundIn, scope: Writer, key: Key) -> JSONResponse:
        effect = _refund(scope, body, key, settings.sandbox_refund_window_days)
        return await mutate(scope, key, "refund", body.model_dump(), effect)

    @app.get("/refunds/{ref}")
    async def get_refund(ref: str, scope: Reader) -> dict[str, Any]:
        await maybe_fail(scope, "read")
        async with engine.connect() as conn:
            row = await _one(
                conn,
                "SELECT r.ref, r.order_ref, r.amount_cents, r.currency, r.status "
                "FROM sandbox.sb_refunds r JOIN sandbox.sb_orders o "
                " ON o.tenant_id = r.tenant_id AND o.ref = r.order_ref "
                "WHERE r.tenant_id = :t AND r.ref = :r AND o.customer_ref = :c",
                t=scope.tenant_id, r=ref, c=scope.customer_ref,
            )  # fmt: skip
        if row is None:
            raise Reject(404, "refund_not_found")
        return {"sandbox": True, **row}

    @app.post("/tickets")
    async def create_ticket(body: TicketIn, scope: Writer, key: Key) -> JSONResponse:
        return await mutate(scope, key, "ticket", body.model_dump(), _ticket(scope, body, key))

    @app.get("/tickets/{ref}")
    async def get_ticket(ref: str, scope: Reader) -> dict[str, Any]:
        await maybe_fail(scope, "read")
        async with engine.connect() as conn:
            row = await _one(
                conn,
                "SELECT ref, order_ref, subject, status FROM sandbox.sb_tickets "
                "WHERE tenant_id = :t AND ref = :r AND customer_ref = :c",
                t=scope.tenant_id, r=ref, c=scope.customer_ref,
            )  # fmt: skip
        if row is None:
            raise Reject(404, "ticket_not_found")
        return {"sandbox": True, **row}

    @app.get("/idempotency/{key}")
    async def lookup_key(key: str, scope: Reader) -> dict[str, Any]:
        """For reconciliation. "not_found" means nothing is committed YET: a request still in
        flight may commit later, so it is not proof that nothing will happen."""
        await maybe_fail(scope, "lookup")
        async with engine.connect() as conn:
            row = await _one(
                conn,
                "SELECT operation, status_code, response FROM sandbox.sb_idempotency "
                "WHERE tenant_id = :t AND key = :k AND customer_ref = :c",
                t=scope.tenant_id, k=key, c=scope.customer_ref,
            )  # fmt: skip
        if row is None:
            return {"state": "not_found"}
        return {"state": "completed", **row}

    @app.post("/notifications/email", status_code=202)
    async def send_mail(body: MailIn, scope: Identity) -> dict[str, str]:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO sandbox.sb_outbox (tenant_id, recipient, subject, body) "
                    "VALUES (:t,:r,:s,:b)"
                ),
                {"t": scope.tenant_id, "r": body.recipient, "s": body.subject, "b": body.body},
            )
        return {"status": "queued"}

    # ---- test controls: scoped to one tenant, disabled in production ----------------------
    if settings.env != "production":

        @app.get("/test-controls/outbox")
        async def outbox(scope: Inbox) -> list[dict[str, Any]]:
            async with engine.connect() as conn:
                rows = await _rows(
                    conn,
                    "SELECT recipient, subject, body, created_at FROM sandbox.sb_outbox "
                    "WHERE tenant_id = :t ORDER BY id DESC LIMIT 10",
                    t=scope.tenant_id,
                )  # fmt: skip
            return [{**r, "created_at": _iso(r["created_at"])} for r in rows]

        @app.get("/test-controls/faults")
        async def list_faults(scope: FaultAdmin) -> list[dict[str, Any]]:
            async with engine.connect() as conn:
                return await _rows(
                    conn,
                    "SELECT operation, mode, delay_ms, remaining FROM sandbox.sb_faults "
                    "WHERE tenant_id = :t AND (remaining IS NULL OR remaining > 0) "
                    "ORDER BY operation",
                    t=scope.tenant_id,
                )  # fmt: skip

        @app.put("/test-controls/faults")
        async def set_fault(body: FaultIn, scope: FaultAdmin) -> dict[str, str]:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO sandbox.sb_faults VALUES (:t,:o,:m,:d,:r) "
                        "ON CONFLICT (tenant_id, operation) DO UPDATE "
                        "SET mode = :m, delay_ms = :d, remaining = :r"
                    ),
                    {"t": scope.tenant_id, "o": body.operation, "m": body.mode,
                     "d": body.delay_ms, "r": body.remaining},
                )  # fmt: skip
            return {"status": "set"}

        @app.delete("/test-controls/faults")
        async def clear_faults(scope: FaultAdmin) -> dict[str, str]:
            async with engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM sandbox.sb_faults WHERE tenant_id = :t"),
                    {"t": scope.tenant_id},
                )
            return {"status": "cleared"}

    return app
