"""HTTP client for the internal speech service. Never falls back to any other service: if
the local service is unavailable, voice is unavailable and the customer types."""

from typing import Any

import httpx


class SpeechUnavailable(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class SpeechClient:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, transport=self.transport,
                                 timeout=httpx.Timeout(45, connect=3), trust_env=False)  # fmt: skip

    async def _post(self, path: str, **kw: Any) -> httpx.Response:
        if not self.configured:
            raise SpeechUnavailable("not configured")
        try:
            async with self._client() as client:
                res = await client.post(path, **kw)
        except httpx.HTTPError as exc:
            raise SpeechUnavailable(type(exc).__name__) from None
        if res.status_code in (500, 502, 503, 504):
            raise SpeechUnavailable("busy" if res.status_code == 503 else "failed")
        return res

    async def transcribe(self, wav_bytes: bytes) -> dict[str, Any]:
        res = await self._post("/stt", content=wav_bytes,
                               headers={"Content-Type": "audio/wav"})  # fmt: skip
        if res.status_code == 422:
            raise ValueError(res.json().get("error", "Unsupported audio"))
        res.raise_for_status()
        data: dict[str, Any] = res.json()
        return data

    async def synthesize(self, text: str) -> tuple[bytes, bool, int]:
        res = await self._post("/tts", json={"text": text})
        if res.status_code != 200 or res.headers.get("content-type") != "audio/wav":
            raise SpeechUnavailable("failed")
        simulated = res.headers.get("x-speech-simulated") == "true"
        return res.content, simulated, int(res.headers.get("x-speech-ms", "0") or 0)
