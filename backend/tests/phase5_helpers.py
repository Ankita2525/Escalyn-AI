"""A real HTTP server (live streams cannot be tested through an in-memory transport, which
buffers the whole response) and a small Server-Sent Events reader."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import uvicorn
from httpx import AsyncClient, Response

from app.config import Settings
from app.main import create_app
from tests.agent_helpers import Scripted
from tests.conftest import _free_port


@asynccontextmanager
async def live(llm: Scripted | None = None, **settings: Any) -> AsyncIterator[AsyncClient]:
    config = Settings(llm_retry_backoff_seconds=0.01, **settings)
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(config, llm=llm or Scripted()),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            timeout_graceful_shutdown=1,
        )  # fmt: skip
    )
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.02)
        assert server.started
        async with AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            yield client
    finally:
        server.should_exit = True
        await task


@dataclass
class Frame:
    event: str
    data: dict[str, Any]
    id: int | None


class Stream:
    def __init__(self, response: Response) -> None:
        self.response = response
        self.lines = response.aiter_lines()
        self.seen: list[Frame] = []

    async def next(self, timeout: float = 5) -> Frame:  # noqa: ASYNC109
        async with asyncio.timeout(timeout):
            event, data, ident = "", "", None
            while True:
                line = await anext(self.lines)
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    data = line[6:]
                elif line.startswith("id: "):
                    ident = int(line[4:])
                elif line == "" and event:
                    frame = Frame(event, json.loads(data), ident)
                    self.seen.append(frame)
                    return frame

    async def until(self, match: Callable[[Frame], bool], timeout: float = 5) -> list[Frame]:  # noqa: ASYNC109
        got = []
        async with asyncio.timeout(timeout):
            while True:
                got.append(await self.next(timeout))
                if match(got[-1]):
                    return got

    async def quiet(self, seconds: float = 0.5) -> list[Frame]:
        """Everything that arrives in a short window. The stream cannot be reused after."""
        got: list[Frame] = []
        try:
            async with asyncio.timeout(seconds):
                while True:
                    got.append(await self.next(seconds * 2))
        except (TimeoutError, StopAsyncIteration):
            return got


@asynccontextmanager
async def listen(c: AsyncClient, url: str, headers: dict[str, str]) -> AsyncIterator[Stream]:
    async with c.stream("GET", url, headers=headers) as response:
        assert response.status_code == 200, await response.aread()
        yield Stream(response)


def is_type(kind: str) -> Callable[[Frame], bool]:
    return lambda f: f.event == "change" and f.data["type"] == kind


async def turn_events(stream: Stream, timeout: float = 10) -> list[Frame]:  # noqa: ASYNC109
    """Everything up to the end of one answered turn. The AI message and `turn.finished`
    commit together, in either order."""
    got: list[Frame] = []

    def done(_: Frame) -> bool:
        types = [f.data.get("type") for f in got]
        return "turn.finished" in types and types.count("message.created") >= 2

    async with asyncio.timeout(timeout):
        while True:
            got.append(await stream.next(timeout))
            if done(got[-1]):
                return got


def customer_url(conversation: str, after: int | None = None) -> str:
    suffix = "" if after is None else f"?after={after}"
    return f"/api/v1/public/conversations/{conversation}/events{suffix}"


async def reply(
    c: AsyncClient, who: dict[str, str], conversation: str, content: str, **extra: Any
) -> Response:
    return await c.post(
        f"/api/v1/inbox/{conversation}/messages",
        headers=who,
        json={"content": content, "client_id": str(uuid4()), **extra},
    )


async def takeover(c: AsyncClient, who: dict[str, str], conversation: str) -> Response:
    return await c.post(f"/api/v1/conversations/{conversation}/takeover", headers=who)


async def inbox_detail(c: AsyncClient, who: dict[str, str], conversation: str) -> Any:
    res = await c.get(f"/api/v1/inbox/{conversation}", headers=who)
    assert res.status_code == 200, res.text
    return res.json()


async def thread(c: AsyncClient, headers: dict[str, str], conversation: str) -> list[Any]:
    res = await c.get(f"/api/v1/public/conversations/{conversation}/messages", headers=headers)
    assert res.status_code == 200, res.text
    rows: list[Any] = res.json()
    return rows
