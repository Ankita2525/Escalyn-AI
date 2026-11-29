"""HTTP client for Escalyn's API. Sends only the scoped MCP credential; errors never echo it."""

from typing import Any

import httpx


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"Escalyn API refused the request (HTTP {status}): {message}")
        self.status = status


class EscalynApi:
    def __init__(
        self, base_url: str, credential: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._base_url = base_url
        self._credential = credential
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    def __repr__(self) -> str:
        return f"EscalynApi({self._base_url!r}, credential=<hidden>)"

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:  # created inside the server's own event loop
            self._client = httpx.AsyncClient(
                base_url=self._base_url, transport=self._transport, trust_env=False,
                timeout=httpx.Timeout(60, connect=5), follow_redirects=False,
                headers={"Authorization": f"Bearer {self._credential}"},
            )  # fmt: skip
        return self._client

    async def call(
        self, method: str, path: str, *, params: dict[str, Any] | None = None,
        json: Any = None,
    ) -> Any:  # fmt: skip
        query = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            res = await self._http().request(method, f"/api/v1{path}", params=query, json=json)
        except httpx.HTTPError as exc:
            raise ApiError(0, f"could not reach the API ({type(exc).__name__})") from None
        if res.status_code >= 400:
            try:
                detail = str(res.json().get("detail") or res.json().get("title") or "")
            except ValueError:
                detail = ""
            raise ApiError(res.status_code, detail[:200] or res.reason_phrase)
        return res.json() if res.content else None

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
