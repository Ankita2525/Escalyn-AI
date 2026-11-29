"""Phase 8C: the speech service and its strict WAV parser (no database involved)."""

import os
import struct
import subprocess
import sys

import httpx
import pytest

from speech import wav
from speech.engine import MockEngine
from speech.service import create_app
from tests.voice_helpers import silence, tone


def test_a_valid_clip_parses_and_extra_chunks_are_tolerated() -> None:
    clip = tone(1.0)
    pcm = wav.parse(clip)
    assert pcm.seconds == 1.0 and len(pcm.samples) == 32000
    # A LIST chunk before the data (some recorders add one) is skipped, not trusted.
    frames = clip[44:]
    body = (b"WAVE" + clip[12:36] + b"LIST" + struct.pack("<I", 4) + b"INFO"
            + b"data" + struct.pack("<I", len(frames)) + frames)  # fmt: skip
    assert wav.parse(b"RIFF" + struct.pack("<I", len(body)) + body).seconds == 1.0


def test_chunk_count_and_overlapping_chunks_are_refused() -> None:
    frames = tone(0.5)[44:]
    junk = b"".join(b"junk" + struct.pack("<I", 0) for _ in range(40))
    body = b"WAVE" + junk + tone(0.5)[12:36] + b"data" + struct.pack("<I", len(frames)) + frames
    with pytest.raises(wav.BadAudio, match="too many sections"):
        wav.parse(b"RIFF" + struct.pack("<I", len(body)) + body)
    lying = bytearray(tone(0.5))
    struct.pack_into("<I", lying, 40, len(lying))  # data chunk claims more than exists
    with pytest.raises(wav.BadAudio):
        wav.parse(bytes(lying))


def test_rms_distinguishes_silence() -> None:
    assert wav.rms(wav.parse(silence()).samples) == 0
    assert wav.rms(wav.parse(tone()).samples) > 0.05


async def service(engine: MockEngine | None = None) -> httpx.AsyncClient:
    app = create_app(engine or MockEngine())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://speech")


async def test_stt_and_tts_contracts(capsys: pytest.CaptureFixture[str]) -> None:
    async with await service(MockEngine(transcript="private words")) as c:
        assert (await c.get("/healthz")).json() == {"status": "ok", "engine": "mock",
                                                     "simulated": True}  # fmt: skip
        stt = (await c.post("/stt", content=tone(1.0))).json()
        assert stt["text"] == "private words" and stt["simulated"] is True
        assert (await c.post("/stt", content=b"\x00" * (wav.MAX_BYTES + 1))).status_code == 422
        assert (await c.post("/stt", content=b"not audio")).status_code == 422
        speech = await c.post("/tts", json={"text": "Returns are accepted within 30 days."})
        assert speech.status_code == 200 and speech.content[:4] == b"RIFF"
        assert speech.headers["x-speech-simulated"] == "true"
        for bad in ({"text": ""}, {"text": "x" * 601}, {"words": "hi"}, ["text"]):
            assert (await c.post("/tts", json=bad)).status_code == 422
    out = capsys.readouterr().out
    assert "private words" not in out and "Returns are accepted" not in out


def test_the_mock_engine_is_refused_in_production() -> None:
    env = {**os.environ, "ENV": "production", "SPEECH_ENGINE": "mock"}
    run = subprocess.run([sys.executable, "-c", "from speech.engine import build; build()"],  # noqa: S603
                         env=env, capture_output=True, text=True, timeout=60)  # fmt: skip
    assert run.returncode != 0 and "refused when ENV=production" in run.stderr
