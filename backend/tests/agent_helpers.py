"""A scripted LLM: the labeled mock, with chosen roles replaced to force a behaviour."""

import inspect
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from app.modules.agents.llm.base import LLMRequest, LLMResponse
from app.modules.agents.llm.mock import MockProvider

# A step is a dict (JSON reply), a str (raw reply), an Exception (raised), or a function
# of the request returning any of those. A list is consumed one item per call.
Step = Any


class Scripted(MockProvider):
    def __init__(self, **scripts: Step) -> None:
        self.scripts = scripts
        self.requests: list[LLMRequest] = []

    def roles(self) -> list[str]:
        return [r.role for r in self.requests]

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        step = self.scripts.get(request.role)
        if isinstance(step, list):
            step = step.pop(0) if step else None
        if isinstance(step, Callable):  # type: ignore[arg-type]
            step = step(request)
            if inspect.isawaitable(step):
                step = await step
        if step is None:
            return await super().complete(request)
        if isinstance(step, BaseException):
            raise step
        return LLMResponse(step if isinstance(step, str) else json.dumps(step), "scripted", 10, 5)


@asynccontextmanager
async def agents(llm: Scripted | None = None, **settings: Any) -> AsyncIterator[AsyncClient]:
    config = Settings(llm_retry_backoff_seconds=0.01, **settings)
    app = create_app(config, llm=llm or Scripted())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        yield client


async def chat(c: AsyncClient, headers: dict[str, str], conversation: str, text: str) -> Any:
    return await c.post(
        f"/api/v1/public/conversations/{conversation}/messages",
        headers=headers,
        json={"content": text},
    )


async def new_conversation(c: AsyncClient, headers: dict[str, str]) -> str:
    res = await c.post("/api/v1/public/conversations", headers=headers)
    assert res.status_code == 201, res.text
    conversation: str = res.json()["id"]
    return conversation


def route(mode: str, *targets: str, intent: str | None = None, query: str | None = None) -> Any:
    default = {"parallel": "knowledge_and_transaction", "sequential": "knowledge_and_transaction",
               "escalate": "human_handoff", "direct": "smalltalk"}  # fmt: skip
    return {
        "intent": intent or default.get(mode) or targets[0],
        "mode": mode,
        "targets": list(targets),
        "knowledge_query": query,
        "clarifying_question": None,
    }


def passage_ref(request: LLMRequest, contains: str) -> int:
    ref: int = next(p["ref"] for p in request.payload["passages"] if contains in p["text"])
    return ref


def assessment(ref: int, claim: str, quote: str, **extra: Any) -> dict[str, Any]:
    return {
        "passage_verdicts": [{"ref": ref, "answers_question": True}],
        "status": "answered",
        "claims": [{"text": claim, "ref": ref, "quote": quote}],
        "needs_account_data": False,
        **extra,
    }


def verdict(supported: bool, answers: bool) -> dict[str, Any]:
    return {"verdicts": [{"claim_index": 0, "supported": supported, "answers_question": answers}]}
