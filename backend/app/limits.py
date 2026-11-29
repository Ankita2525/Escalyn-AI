"""Reject oversized request bodies before the multipart or JSON parser sees them."""

import re

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import problem
from speech import wav

DEFAULT_LIMIT = 256 * 1024
MULTIPART_OVERHEAD = 64 * 1024
UPLOAD_PATH = re.compile(r"/api/v1/documents(/[0-9a-fA-F-]{36}/versions)?/?")
# Phase 8C: one voice clip (30 s of 16 kHz mono 16-bit WAV). Only on this exact route.
VOICE_PATH = re.compile(r"/api/v1/public/conversations/[0-9a-fA-F-]{36}/voice/transcribe")
VOICE_LIMIT = wav.MAX_BYTES


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_upload_bytes: int) -> None:
        self.app = app
        self.upload_limit = max_upload_bytes + MULTIPART_OVERHEAD

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        post = scope["method"] == "POST"
        is_upload = post and UPLOAD_PATH.fullmatch(scope["path"])
        is_voice = post and VOICE_PATH.fullmatch(scope["path"])
        limit = self.upload_limit if is_upload else VOICE_LIMIT if is_voice else DEFAULT_LIMIT
        too_large = problem(413, "Request body is too large")
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            return await too_large(scope, receive, send)
        # Content-Length can be absent or false, so count the bytes (bounded buffering).
        messages: list[Message] = []
        size = 0
        while True:
            message = await receive()
            messages.append(message)
            size += len(message.get("body", b""))
            if size > limit:
                return await too_large(scope, receive, send)
            if message["type"] != "http.request" or not message.get("more_body"):
                break

        async def replay() -> Message:
            return messages.pop(0) if messages else await receive()

        await self.app(scope, replay, send)
