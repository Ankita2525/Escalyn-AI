"""Internal speech RPC (reachable only by the API on the internal `speech_rpc` network).

    uvicorn speech.service:app --host 0.0.0.0 --port 8300

POST /stt  body: WAV bytes (validated again here) -> {"text", "no_speech", "seconds", "stt_ms"}
POST /tts  body: {"text"} (<= 600 chars)          -> audio/wav
GET /healthz
One inference at a time (CPU bound); a second caller waits up to 5 s, then gets 503. Audio is
handled in memory only: nothing is written to disk and nothing about the content is logged."""

import asyncio
import json
import time
from collections.abc import Callable
from typing import TypeVar

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from speech import wav
from speech.engine import MAX_TTS_CHARS, Engine, build

T = TypeVar("T")
QUEUE_WAIT = 5.0
INFERENCE_TIMEOUT = 30.0


def create_app(engine: Engine | None = None) -> Starlette:
    state: dict[str, Engine] = {}
    slot = asyncio.Semaphore(1)

    def current() -> Engine:
        if "engine" not in state:
            state["engine"] = engine or build()
        return state["engine"]

    async def read(request: Request, limit: int) -> bytes:
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > limit:
                raise ValueError("too large")
        return bytes(body)

    async def run(fn: Callable[..., T], *args: object) -> T | None:
        try:
            await asyncio.wait_for(slot.acquire(), QUEUE_WAIT)
        except TimeoutError:
            return None
        try:
            return await asyncio.wait_for(asyncio.to_thread(fn, *args), INFERENCE_TIMEOUT)
        finally:
            slot.release()

    def log(event: str, **fields: object) -> None:  # durations and categories only
        print(json.dumps({"event": event, **fields}), flush=True)

    async def stt(request: Request) -> Response:
        started = time.monotonic()
        try:
            pcm = wav.parse(await read(request, wav.MAX_BYTES))
        except ValueError as exc:
            log("stt", outcome="bad_audio")
            reason = str(exc) if isinstance(exc, wav.BadAudio) else "The recording is too long."
            return JSONResponse({"error": reason}, status_code=422)
        engine = current()
        try:
            result = await run(engine.transcribe, pcm)
        except Exception as exc:  # report a category, never the audio or text
            log("stt", outcome="error", kind=type(exc).__name__)
            return JSONResponse({"error": "transcription failed"}, status_code=500)
        if result is None:
            log("stt", outcome="busy")
            return JSONResponse({"error": "busy"}, status_code=503)
        log("stt", outcome="no_speech" if result.no_speech else "ok",
            seconds=round(pcm.seconds, 2), stt_ms=result.stt_ms,
            total_ms=int((time.monotonic() - started) * 1000))  # fmt: skip
        return JSONResponse({
            "text": result.text, "no_speech": result.no_speech,
            "seconds": round(pcm.seconds, 2), "stt_ms": result.stt_ms,
            "engine": engine.name, "simulated": engine.simulated,
        })  # fmt: skip

    async def tts(request: Request) -> Response:
        try:
            body = json.loads(await read(request, 8 * 1024))
            text = body["text"] if isinstance(body, dict) else None
        except (ValueError, KeyError):
            text = None
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TTS_CHARS:
            return JSONResponse({"error": "text required (600 characters at most)"}, 422)
        engine = current()
        try:
            result = await run(engine.synthesize, text)
        except Exception as exc:
            log("tts", outcome="error", kind=type(exc).__name__)
            return JSONResponse({"error": "synthesis failed"}, status_code=500)
        if result is None:
            log("tts", outcome="busy")
            return JSONResponse({"error": "busy"}, status_code=503)
        log("tts", outcome="ok", chars=len(text), seconds=round(result.seconds, 2),
            tts_ms=result.tts_ms)  # fmt: skip
        return Response(result.wav, media_type="audio/wav", headers={
            "X-Speech-Engine": engine.name, "X-Speech-Simulated": str(engine.simulated).lower(),
            "X-Speech-Ms": str(result.tts_ms)})  # fmt: skip

    async def health(_: Request) -> JSONResponse:
        engine = current()
        return JSONResponse({"status": "ok", "engine": engine.name, "simulated": engine.simulated})

    return Starlette(routes=[Route("/stt", stt, methods=["POST"]),
                             Route("/tts", tts, methods=["POST"]),
                             Route("/healthz", health)])  # fmt: skip


app = create_app()
