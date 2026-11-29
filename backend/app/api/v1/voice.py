"""Customer voice routes (Phase 8C). Voice is an input/output layer only:

- transcribe: audio in, text out. It creates NO message: the widget puts the text in the
  message box, the customer reviews/edits it and sends it with the normal message route
  (same quotas, agents, guards, verification, confirmation and approval rules).
- speech: read ONE existing, eligible message of the customer's own conversation aloud. There
  is no endpoint that speaks arbitrary text.

Customer token required (MCP credentials are staff credentials and are refused); the tenant
must have voice enabled; ownership is checked as for every customer route. Nothing about the
audio or transcript is logged or stored."""

import time
from uuid import UUID

import structlog
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.auth.deps import Bearer, Config, get_customer
from app.models import Message, Tenant
from app.modules.conversations.service import get_owned_conversation
from app.modules.support.widget import config_for
from app.modules.voice.client import SpeechClient, SpeechUnavailable
from app.modules.voice.limits import VoiceLimiter
from app.modules.voice.policy import speakable, spoken_text
from speech import wav

router = APIRouter(prefix="/public", tags=["voice"])
log = structlog.get_logger()
UNAVAILABLE = "Voice is unavailable right now. Please type your message."
NOT_SPOKEN = (
    "This message is not read aloud: it may contain personal or account details. "
    "The text is on screen."
)
AUDIO_TYPES = {"audio/wav", "audio/x-wav", "audio/wave"}


class TranscriptOut(BaseModel):
    text: str
    no_speech: bool
    seconds: float
    simulated: bool  # true = SIMULATED speech recognition (test/development engine)


async def _authorize(request: Request, settings: Config, credentials: Bearer,
                     conversation_id: UUID, message_id: UUID | None = None,
                     ) -> tuple[UUID, UUID, str]:  # fmt: skip
    """Customer, ownership and tenant voice setting (and, for speech, the message), in one
    short transaction under the customer's own row-level-security context. The speech call
    happens after it, so no database transaction waits on inference."""
    async with request.app.state.runtime.sessions() as db, db.begin():
        customer = await get_customer(db, settings, credentials)
        conversation = await get_owned_conversation(db, customer, conversation_id)
        tenant = await db.get(Tenant, customer.tenant_id)
        enabled = tenant is not None and config_for(tenant.name, tenant.settings).voice_enabled
        if not enabled:
            raise HTTPException(403, "Voice is not enabled for this chat.")
        text = ""
        if message_id is None:
            if conversation.status == "resolved":
                raise HTTPException(409, "This conversation is resolved. Start a new one.")
        else:
            message = await db.scalar(select(Message).where(
                Message.id == message_id, Message.conversation_id == conversation.id,
                Message.tenant_id == customer.tenant_id))  # fmt: skip
            if message is None:
                raise HTTPException(404, "Message not found")
            if not speakable(message):
                raise HTTPException(403, NOT_SPOKEN)
            text = spoken_text(message.content)
        return customer.tenant_id, customer.session_id, text


@router.post("/conversations/{conversation_id}/voice/transcribe")
async def transcribe(
    conversation_id: UUID, request: Request, settings: Config, credentials: Bearer
) -> TranscriptOut:
    tenant, session, _ = await _authorize(request, settings, credentials, conversation_id)
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in AUDIO_TYPES:
        raise HTTPException(415, "Send the recording as audio/wav.")
    data = await request.body()  # BodyLimitMiddleware already capped it
    try:
        pcm = wav.parse(data)  # checks the bytes themselves, before anything else sees them
    except wav.BadAudio as exc:
        raise HTTPException(422, str(exc)) from None
    speech: SpeechClient = request.app.state.speech
    limiter: VoiceLimiter = request.app.state.voice_limiter
    started = time.monotonic()
    async with limiter.slot("stt", tenant, session):
        try:
            result = await speech.transcribe(data)
        except SpeechUnavailable as exc:
            log.warning("voice_stt", outcome="unavailable", reason=exc.reason)
            raise HTTPException(503, UNAVAILABLE) from None
        except ValueError:
            raise HTTPException(422, "Unsupported audio.") from None
    log.info("voice_stt", outcome="no_speech" if result.get("no_speech") else "ok",
             seconds=round(pcm.seconds, 2), stt_ms=result.get("stt_ms"),
             total_ms=int((time.monotonic() - started) * 1000))  # fmt: skip
    return TranscriptOut(
        text=str(result.get("text", ""))[:1000], no_speech=bool(result.get("no_speech")),
        seconds=round(pcm.seconds, 2), simulated=bool(result.get("simulated")),
    )  # fmt: skip


@router.post("/conversations/{conversation_id}/messages/{message_id}/speech",
             response_class=Response,
             responses={200: {"content": {"audio/wav": {}}}})  # fmt: skip
async def speech_for_message(
    conversation_id: UUID,
    message_id: UUID,
    request: Request,
    settings: Config,
    credentials: Bearer,
) -> Response:
    tenant, session, text = await _authorize(
        request, settings, credentials, conversation_id, message_id
    )
    speech: SpeechClient = request.app.state.speech
    limiter: VoiceLimiter = request.app.state.tts_limiter
    async with limiter.slot("tts", tenant, session):
        try:
            audio, simulated, tts_ms = await speech.synthesize(text)
        except SpeechUnavailable as exc:
            log.warning("voice_tts", outcome="unavailable", reason=exc.reason)
            raise HTTPException(
                503, "Audio is unavailable right now. The text is on screen."
            ) from None
    log.info("voice_tts", outcome="ok", chars=len(text), tts_ms=tts_ms)
    return Response(audio, media_type="audio/wav", headers={
        "Cache-Control": "no-store", "X-Speech-Simulated": str(simulated).lower()})  # fmt: skip
