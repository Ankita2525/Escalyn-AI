"""Shared helpers for the Phase 8C voice tests: synthetic audio (no recordings) and an
in-process speech service."""

import math
import struct
from typing import Any

import httpx
from httpx import AsyncClient

from app.modules.voice.client import SpeechClient
from speech.engine import MockEngine
from speech.service import create_app as create_speech
from speech.wav import SAMPLE_RATE, encode

API = "/api/v1"


def tone(seconds: float = 1.0, amplitude: int = 6000, rate: int = SAMPLE_RATE) -> bytes:
    n = int(seconds * rate)
    wave = (int(amplitude * math.sin(2 * math.pi * 300 * i / rate)) for i in range(n))
    return encode(b"".join(struct.pack("<h", v) for v in wave), rate)


def silence(seconds: float = 1.0) -> bytes:
    return encode(bytes(int(seconds * SAMPLE_RATE) * 2), SAMPLE_RATE)


def use_speech(c: AsyncClient, engine: Any = None) -> MockEngine:
    """Point the API at an in-process speech service running the labelled mock engine."""
    engine = engine or MockEngine()
    app = c._transport.app  # type: ignore[attr-defined]
    app.state.speech = SpeechClient(
        "http://speech.invalid:8300", transport=httpx.ASGITransport(app=create_speech(engine))
    )
    return engine


async def enable_voice(c: AsyncClient, admin: dict[str, str], on: bool = True) -> None:
    current = (await c.get(f"{API}/widget-config", headers=admin)).json()
    body = {k: v for k, v in current.items() if k != "widget_public_key"}
    res = await c.put(f"{API}/widget-config", headers=admin, json={**body, "voice_enabled": on})
    assert res.status_code == 200, res.text


async def transcribe(c: AsyncClient, headers: dict[str, str], cid: str, data: bytes,
                     content_type: str = "audio/wav") -> httpx.Response:  # fmt: skip
    return await c.post(f"{API}/public/conversations/{cid}/voice/transcribe", content=data,
                        headers={**headers, "Content-Type": content_type})  # fmt: skip
