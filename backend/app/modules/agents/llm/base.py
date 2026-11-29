from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class LLMRequest:
    role: str  # which agent prompt this is: supervisor, knowledge, verifier, ...
    model: str
    system: str
    user: str  # rendered prompt; untrusted content is JSON-escaped inside it
    payload: dict[str, Any]  # the same inputs as data (read by the mock only)
    schema_name: str
    json_schema: dict[str, Any]
    max_output_tokens: int


@dataclass(frozen=True)
class LLMResponse:
    content: str  # final JSON text only. Reasoning is never requested or stored.
    model: str
    tokens_in: int | None = None  # None = the provider did not report it
    tokens_out: int | None = None


class LLMError(Exception):
    """Messages must stay free of prompts, completions and credentials: they are traced."""

    code = "llm_error"


class RateLimited(LLMError):
    code = "rate_limited"

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("Provider rate limit reached")
        self.retry_after = retry_after


class ProviderUnavailable(LLMError):
    code = "provider_unavailable"


class ProviderRejected(LLMError):
    """Auth, bad model id, bad request: retrying cannot help."""

    code = "provider_rejected"


class MalformedOutput(LLMError):
    code = "malformed_output"


class LLMProvider(Protocol):
    name: str
    simulated: bool

    async def complete(self, request: LLMRequest) -> LLMResponse: ...
