"""CommerceAdapter: the only way Escalyn talks to the commerce system. Typed, over HTTP.

Every call carries a short-lived signed scope naming the tenant and (verified) customer. Both
come from server-side records; nothing a model or browser says reaches them.

Errors say what is KNOWN, because that decides what may happen next:
  CommerceRejected   definite answer: nothing happened
  CommerceNotSent    the request never left: nothing happened
  CommerceUncertain  sent, outcome unknown: a mutation MIGHT have happened. Reconcile.
Mutations are never retried here. Reads are retried once.
"""

import time
from typing import Any, Literal, Protocol
from urllib.parse import quote
from uuid import UUID

import httpx
import jwt
from pydantic import BaseModel, ValidationError

AUDIENCE = "sandbox-commerce"
TOKEN_TTL_SECONDS = 60


class CommerceError(Exception):
    code = "commerce_error"

    def __init__(self, code: str | None = None) -> None:
        super().__init__(code or self.code)
        self.code = code or type(self).code


class CommerceRejected(CommerceError):
    code = "rejected"


class CommerceNotFound(CommerceRejected):
    code = "not_found"


class CommerceUnavailable(CommerceError):
    """The system could not give an answer."""

    code = "unavailable"


class CommerceNotSent(CommerceUnavailable):
    code = "not_sent"


class CommerceUncertain(CommerceUnavailable):
    code = "outcome_uncertain"


class Customer(BaseModel):
    ref: str
    email: str
    name: str


class Item(BaseModel):
    sku: str
    name: str
    quantity: int
    unit_price_cents: int
    refunded: bool


class OrderSummary(BaseModel):
    ref: str
    status: str
    total_cents: int
    currency: str


class Order(OrderSummary):
    sandbox: Literal[True]  # refuse to treat anything unlabeled as this sandbox
    customer_ref: str
    refunded_cents: int
    placed_at: str
    delivered_at: str | None
    cancelled_at: str | None
    items: list[Item]


class Shipment(BaseModel):
    carrier: str
    tracking_number: str
    status: str
    last_location: str
    updated_at: str


class Tracking(BaseModel):
    sandbox: Literal[True]
    order_ref: str
    order_status: str
    shipment: Shipment | None


class Eligibility(BaseModel):
    sandbox: Literal[True]
    order_ref: str
    eligible: bool
    reason: str | None
    item_skus: list[str]
    refundable_cents: int
    currency: str
    delivered_at: str | None


class Receipt(BaseModel):
    """What a mutation returns. It is a CLAIM of success until the resource is re-read."""

    sandbox: Literal[True]
    resource_type: Literal["order", "refund", "ticket"]
    resource_ref: str


class Refund(BaseModel):
    sandbox: Literal[True]
    ref: str
    order_ref: str
    amount_cents: int
    currency: str
    status: str


class Ticket(BaseModel):
    sandbox: Literal[True]
    ref: str
    order_ref: str | None
    subject: str
    status: str


class KeyStatus(BaseModel):
    state: Literal["not_found", "completed"]
    operation: str | None = None
    status_code: int | None = None
    response: dict[str, Any] | None = None


class CustomerScope(BaseModel, frozen=True):
    tenant_id: UUID
    customer_ref: str


class Health(BaseModel):
    """Result of one live call to the commerce service's own health check."""

    status: Literal["ok", "unhealthy", "unreachable", "not_configured"]
    detail: str | None = None  # e.g. "timeout", "connection_failed", "http_503"
    latency_ms: int | None = None
    sandbox: bool | None = None  # as reported by the service itself


class CommerceAdapter(Protocol):
    async def health(self) -> Health: ...
    async def find_customer(self, tenant_id: UUID, email: str) -> Customer | None: ...
    async def send_email(self, tenant_id: UUID, to: str, subject: str, body: str) -> None: ...
    async def get_customer(self, scope: CustomerScope) -> Customer: ...
    async def list_orders(self, scope: CustomerScope) -> list[OrderSummary]: ...
    async def get_order(self, scope: CustomerScope, ref: str) -> Order: ...
    async def track_order(self, scope: CustomerScope, ref: str) -> Tracking: ...
    async def refund_eligibility(
        self, scope: CustomerScope, ref: str, skus: list[str]
    ) -> Eligibility: ...
    async def cancel_order(self, scope: CustomerScope, ref: str, key: str) -> Receipt: ...
    async def create_refund(
        self, scope: CustomerScope, body: dict[str, Any], key: str
    ) -> Receipt: ...
    async def create_ticket(
        self, scope: CustomerScope, body: dict[str, Any], key: str
    ) -> Receipt: ...
    async def get_refund(self, scope: CustomerScope, ref: str) -> Refund: ...
    async def get_ticket(self, scope: CustomerScope, ref: str) -> Ticket: ...
    async def key_status(self, scope: CustomerScope, key: str) -> KeyStatus: ...


class HttpCommerceAdapter:
    def __init__(
        self, base_url: str, secret: str, timeout: float = 3, connect_timeout: float = 2
    ) -> None:
        self._base = base_url.rstrip("/")
        self._secret = secret
        self._timeout = httpx.Timeout(timeout, connect=connect_timeout)

    def _token(self, tenant_id: UUID, scopes: list[str], customer: str | None = None) -> str:
        now = int(time.time())
        claims = {
            "aud": AUDIENCE, "iat": now, "exp": now + TOKEN_TTL_SECONDS,
            "tid": str(tenant_id), "scp": scopes,
        }  # fmt: skip
        if customer:
            claims["cus"] = customer
        return jwt.encode(claims, self._secret, algorithm="HS256")

    async def request(
        self,
        method: str,
        path: str,
        token: str,
        *,
        mutation: bool = False,
        json: Any = None,
        key: str | None = None,
    ) -> Any:
        if not self._base:
            raise CommerceNotSent("integration_not_configured")
        headers = {"Authorization": f"Bearer {token}"}
        if key:
            headers["Idempotency-Key"] = key
        attempts = 2 if method == "GET" else 1
        for attempt in range(1, attempts + 1):
            try:
                return await self._once(method, path, headers, json, mutation)
            except CommerceUnavailable:
                if attempt == attempts:
                    raise
        raise AssertionError("unreachable")

    async def _once(
        self, method: str, path: str, headers: dict[str, str], json: Any, mutation: bool
    ) -> Any:
        failure = CommerceUncertain if mutation else CommerceUnavailable
        try:
            async with httpx.AsyncClient(timeout=self._timeout, trust_env=False) as client:
                response = await client.request(
                    method, self._base + path, headers=headers, json=json
                )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise CommerceNotSent() from None
        except httpx.HTTPError as exc:  # read timeout, reset mid-response, protocol error
            raise failure("timeout" if isinstance(exc, httpx.TimeoutException) else None) from None
        status = response.status_code
        # Any 5xx on a mutation is ambiguous: it may have committed before failing.
        if status >= 500 or status == 408:
            raise failure(f"http_{status}")
        try:
            data = response.json()
        except ValueError:
            raise failure("invalid_response") from None
        if status < 300:
            return data
        code = data.get("code") if isinstance(data, dict) else None
        if status == 404:
            raise CommerceNotFound(code or "not_found")
        raise CommerceRejected(code or f"http_{status}")

    async def _typed[T: BaseModel](
        self, model: type[T], method: str, path: str, token: str, **kwargs: Any
    ) -> T:
        data = await self.request(method, path, token, **kwargs)
        try:
            return model.model_validate(data)
        except ValidationError:
            failure = CommerceUncertain if kwargs.get("mutation") else CommerceUnavailable
            raise failure("invalid_response") from None

    def _read(self, scope: CustomerScope) -> str:
        return self._token(scope.tenant_id, ["orders:read"], scope.customer_ref)

    def _write(self, scope: CustomerScope) -> str:
        return self._token(scope.tenant_id, ["orders:write"], scope.customer_ref)

    async def find_customer(self, tenant_id: UUID, email: str) -> Customer | None:
        data = await self.request(
            "POST", "/customers/lookup", self._token(tenant_id, ["identity"]),
            json={"email": email},
        )  # fmt: skip
        return Customer.model_validate(data["customer"]) if data["customer"] else None

    async def send_email(self, tenant_id: UUID, to: str, subject: str, body: str) -> None:
        await self.request(
            "POST", "/notifications/email", self._token(tenant_id, ["identity"]),
            json={"recipient": to, "subject": subject, "body": body},
        )  # fmt: skip

    async def get_customer(self, scope: CustomerScope) -> Customer:
        return await self._typed(Customer, "GET", "/customers/me", self._read(scope))

    async def list_orders(self, scope: CustomerScope) -> list[OrderSummary]:
        data = await self.request("GET", "/orders", self._read(scope))
        return [OrderSummary.model_validate(o) for o in data["orders"]]

    async def get_order(self, scope: CustomerScope, ref: str) -> Order:
        return await self._typed(Order, "GET", f"/orders/{quote(ref, safe='')}", self._read(scope))

    async def track_order(self, scope: CustomerScope, ref: str) -> Tracking:
        path = f"/orders/{quote(ref, safe='')}/tracking"
        return await self._typed(Tracking, "GET", path, self._read(scope))

    async def refund_eligibility(
        self, scope: CustomerScope, ref: str, skus: list[str]
    ) -> Eligibility:
        path = f"/orders/{quote(ref, safe='')}/refund-eligibility?skus={quote(','.join(skus))}"
        return await self._typed(Eligibility, "GET", path, self._read(scope))

    async def cancel_order(self, scope: CustomerScope, ref: str, key: str) -> Receipt:
        return await self._typed(
            Receipt, "POST", f"/orders/{quote(ref, safe='')}/cancel", self._write(scope),
            mutation=True, json={}, key=key,
        )  # fmt: skip

    async def create_refund(self, scope: CustomerScope, body: dict[str, Any], key: str) -> Receipt:
        return await self._typed(
            Receipt, "POST", "/refunds", self._write(scope), mutation=True, json=body, key=key
        )

    async def create_ticket(self, scope: CustomerScope, body: dict[str, Any], key: str) -> Receipt:
        return await self._typed(
            Receipt, "POST", "/tickets", self._write(scope), mutation=True, json=body, key=key
        )

    async def get_refund(self, scope: CustomerScope, ref: str) -> Refund:
        path = f"/refunds/{quote(ref, safe='')}"
        return await self._typed(Refund, "GET", path, self._read(scope))

    async def get_ticket(self, scope: CustomerScope, ref: str) -> Ticket:
        path = f"/tickets/{quote(ref, safe='')}"
        return await self._typed(Ticket, "GET", path, self._read(scope))

    async def key_status(self, scope: CustomerScope, key: str) -> KeyStatus:
        path = f"/idempotency/{quote(key, safe='')}"
        return await self._typed(KeyStatus, "GET", path, self._read(scope))

    # ---- test controls (staff only, non-production; see api/v1/actions.py) ---------------
    async def read_outbox(self, tenant_id: UUID) -> list[dict[str, Any]]:
        data: list[dict[str, Any]] = await self.request(
            "GET", "/test-controls/outbox", self._token(tenant_id, ["inbox"])
        )
        return data

    async def faults(
        self, tenant_id: UUID, method: str = "GET", fault: dict[str, Any] | None = None
    ) -> Any:
        token = self._token(tenant_id, ["faults"])
        return await self.request(method, "/test-controls/faults", token, json=fault)

    async def health(self) -> Health:
        """Calls the service's unauthenticated health check (no token is sent). Reports what
        happened; it never assumes success."""
        if not self._base:
            return Health(status="not_configured")
        started = time.perf_counter()

        def elapsed() -> int:
            return round((time.perf_counter() - started) * 1000)

        try:
            async with httpx.AsyncClient(timeout=self._timeout, trust_env=False) as client:
                response = await client.get(self._base + "/healthz")
        except httpx.TimeoutException:
            return Health(status="unreachable", detail="timeout", latency_ms=elapsed())
        except httpx.HTTPError:
            return Health(status="unreachable", detail="connection_failed", latency_ms=elapsed())
        latency = elapsed()
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code == 200 and isinstance(data, dict) and data.get("status") == "ok":
            return Health(status="ok", latency_ms=latency, sandbox=data.get("sandbox") is True)
        return Health(status="unhealthy", detail=f"http_{response.status_code}", latency_ms=latency)
