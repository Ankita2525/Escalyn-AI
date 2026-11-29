"""Groq's OpenAI-compatible chat API with strict structured output.

Verified against console.groq.com docs (2026-11-27): strict JSON schema is supported for the
gpt-oss models and cannot be combined with tool use or streaming (we need neither: tools are
run by our code), and `include_reasoning=false` keeps model reasoning out of the response.
"""

from typing import Any

import httpx

from app.modules.agents.llm.base import (
    LLMRequest,
    LLMResponse,
    MalformedOutput,
    ProviderRejected,
    ProviderUnavailable,
    RateLimited,
)

# Keywords strict mode may reject. Pydantic still enforces every one of them locally.
_UNSUPPORTED = {
    "default", "title", "minLength", "maxLength", "minItems", "maxItems", "pattern",
    "minimum", "maximum", "format",
}  # fmt: skip


def strict_schema(node: Any) -> Any:
    """Strict mode: every property required, no additional properties."""
    if isinstance(node, list):
        return [strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in ("properties", "$defs"):  # keys here are names, not schema keywords
            out[key] = {name: strict_schema(child) for name, child in value.items()}
        elif key not in _UNSUPPORTED:
            out[key] = strict_schema(value)
    if "properties" in out:
        out["required"] = list(out["properties"])
        out["additionalProperties"] = False
    return out


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return max(0.0, float(response.headers["retry-after"]))
    except (KeyError, ValueError):
        return None


class GroqProvider:
    name = "groq"
    simulated = False

    def __init__(
        self,
        api_key: str,
        base_url: str,
        reasoning_effort: str = "low",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._effort = reasoning_effort
        self._transport = transport  # tests inject httpx.MockTransport

    def body(self, request: LLMRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": request.model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            "temperature": 0,
            "max_completion_tokens": request.max_output_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": request.schema_name,
                    "strict": True,
                    "schema": strict_schema(request.json_schema),
                },
            },
        }
        if "gpt-oss" in request.model:
            body["include_reasoning"] = False
            if self._effort:
                body["reasoning_effort"] = self._effort
        return body

    async def complete(self, request: LLMRequest) -> LLMResponse:
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=60
            ) as client:  # the caller sets a tighter one
                response = await client.post(
                    f"{self._base_url}/chat/completions",
                    json=self.body(request),
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
        except httpx.HTTPError as exc:  # the caller applies the timeout
            raise ProviderUnavailable(f"Network error: {type(exc).__name__}") from None
        status = response.status_code
        if status == 429:
            raise RateLimited(_retry_after(response))
        if status >= 500 or status in (408, 498):
            raise ProviderUnavailable(f"Provider returned HTTP {status}")
        if status >= 400:
            # Never copy the error body into the exception: it can echo the prompt.
            if status == 400 and "json_validate_failed" in response.text:
                raise MalformedOutput("Provider could not produce schema-valid JSON")
            raise ProviderRejected(f"Provider returned HTTP {status}")
        try:
            data = response.json()
            choice = data["choices"][0]
            content = choice["message"]["content"]
            if not isinstance(content, str) or not content:
                raise MalformedOutput("Provider returned no content")
            usage = data.get("usage") or {}
            return LLMResponse(
                content=content,
                model=str(data.get("model") or request.model),
                tokens_in=usage.get("prompt_tokens"),
                tokens_out=usage.get("completion_tokens"),
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise MalformedOutput(f"Unexpected response shape: {type(exc).__name__}") from None
