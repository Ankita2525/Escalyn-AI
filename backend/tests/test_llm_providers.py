"""Groq adapter and configuration, tested against a fake HTTP transport. No network."""

import json
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.modules.agents import contracts
from app.modules.agents.llm import build_provider
from app.modules.agents.llm.base import (
    LLMRequest,
    MalformedOutput,
    ProviderRejected,
    ProviderUnavailable,
    RateLimited,
)
from app.modules.agents.llm.groq import GroqProvider, strict_schema

KEY = "gsk_test_secret_value"
SCHEMAS = [
    contracts.RoutingDecision, contracts.KnowledgeAssessment, contracts.GroundingVerdict,
    contracts.TransactionPlan, contracts.HandoffDraft, contracts.SynthesisPlan,
    contracts.SingleAgentOutput,
]  # fmt: skip


def request(model: str = "openai/gpt-oss-120b") -> LLMRequest:
    return LLMRequest(
        "supervisor", model, "system", "user", {}, "RoutingDecision",
        contracts.RoutingDecision.model_json_schema(), 500,
    )  # fmt: skip


def provider(handler: Any) -> GroqProvider:
    return GroqProvider(KEY, "https://groq.test/openai/v1", transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("schema", SCHEMAS)
def test_every_contract_converts_to_a_strict_schema(schema: Any) -> None:
    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "properties" in node:
                assert node["additionalProperties"] is False
                assert node["required"] == list(node["properties"])
            assert not {"default", "maxLength", "maxItems"} & set(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    converted = strict_schema(schema.model_json_schema())
    walk(converted)
    assert set(converted["properties"]) == set(schema.model_fields)  # no field was lost


async def test_request_hides_reasoning_and_parses_usage() -> None:
    seen: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen.update(json.loads(req.content), auth=req.headers["authorization"])
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "choices": [{"message": {"content": '{"a":1}', "reasoning": "PRIVATE"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            },
        )

    response = await provider(handler).complete(request())
    assert seen["include_reasoning"] is False and seen["reasoning_effort"] == "low"
    assert seen["response_format"]["json_schema"]["strict"] is True
    assert "tools" not in seen and "stream" not in seen and seen["auth"] == f"Bearer {KEY}"
    assert (response.content, response.tokens_in, response.tokens_out) == ('{"a":1}', 12, 3)
    assert "PRIVATE" not in repr(response)


async def test_reasoning_parameters_are_only_sent_to_models_that_accept_them() -> None:
    body = provider(lambda _: httpx.Response(200)).body(request("some/other-model"))
    assert "include_reasoning" not in body and "reasoning_effort" not in body


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(429, headers={"retry-after": "7"}), RateLimited),
        (httpx.Response(503), ProviderUnavailable),
        (httpx.Response(401, text=f"bad key {KEY}"), ProviderRejected),
        (httpx.Response(404, text="model not found"), ProviderRejected),
        (httpx.Response(400, json={"error": {"code": "json_validate_failed"}}), MalformedOutput),
        (httpx.Response(200, text="<html>"), MalformedOutput),
        (httpx.Response(200, json={"choices": []}), MalformedOutput),
        (httpx.Response(200, json={"choices": [{"message": {"content": None}}]}), MalformedOutput),
    ],
)
async def test_http_failures_map_to_safe_errors(
    response: httpx.Response, error: type[Exception]
) -> None:
    with pytest.raises(error) as caught:
        await provider(lambda _: response).complete(request())
    assert KEY not in str(caught.value)
    if isinstance(caught.value, RateLimited):
        assert caught.value.retry_after == 7


async def test_network_errors_are_provider_unavailable() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    with pytest.raises(ProviderUnavailable):
        await provider(handler).complete(request())


def test_configuration_is_validated() -> None:
    with pytest.raises(ValidationError, match="GROQ_API_KEY"):
        Settings(llm_provider="groq", llm_model="openai/gpt-oss-120b")
    with pytest.raises(ValidationError, match="LLM_MODEL"):
        Settings(llm_provider="groq", groq_api_key=KEY)
    groq = Settings(llm_provider="groq", groq_api_key=KEY, llm_model="a", llm_model_verifier="b")
    assert (groq.model_for("supervisor"), groq.model_for("verifier")) == ("a", "b")
    assert build_provider(groq).name == "groq" and build_provider(Settings()).simulated
    assert KEY not in repr(groq)
    with pytest.raises(ValidationError, match="LEASE"):
        Settings(agent_run_lease_seconds=40)
    with pytest.raises(ValueError, match="mock"):
        Settings().model_copy(update={"env": "production"}).assert_llm_allowed()
