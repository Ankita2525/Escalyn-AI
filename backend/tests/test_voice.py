"""Phase 8C: voice is an input/output layer that can never bypass the conversation's rules.

The speech service runs in process with the labelled MOCK engine (deterministic); real
inference is covered by `make voice-smoke` in the speech container."""

import asyncio
import json
import struct
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.voice.client import SpeechClient
from app.modules.voice.limits import VoiceLimiter
from app.modules.voice.policy import speakable, spoken_text
from speech.engine import MockEngine
from speech.wav import MAX_BYTES, SAMPLE_RATE, encode
from tests.helpers import customer, login
from tests.phase4_helpers import sql
from tests.voice_helpers import API, enable_voice, silence, tone, transcribe, use_speech


async def setup(c: AsyncClient, engine: Any = None) -> tuple[dict[str, str], str]:
    use_speech(c, engine)
    await enable_voice(c, await login(c, "admin@acme.example", "acme"))
    headers = await customer(c)
    cid = (await c.post(f"{API}/public/conversations", headers=headers)).json()["id"]
    return headers, cid


async def messages(c: AsyncClient, headers: dict[str, str], cid: str) -> list[dict[str, Any]]:
    res = await c.get(f"{API}/public/conversations/{cid}/messages", headers=headers)
    assert res.status_code == 200, res.text
    found: list[dict[str, Any]] = res.json()
    return found


# ---- transcription never sends anything --------------------------------------------------
async def test_a_transcript_is_returned_and_nothing_is_sent(
    client: AsyncClient, owner: AsyncEngine
) -> None:
    headers, cid = await setup(client)
    res = await transcribe(client, headers, cid, tone(1.2))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body == {"text": "What is the return window?", "no_speech": False, "seconds": 1.2,
                    "simulated": True}  # fmt: skip
    assert await messages(client, headers, cid) == []  # no message, no turn
    runs = await sql(owner, "SELECT count(*) FROM agent_runs")
    assert runs[0][0] == 0


async def test_silence_is_reported_not_guessed(client: AsyncClient) -> None:
    headers, cid = await setup(client)
    body = (await transcribe(client, headers, cid, silence(1.0))).json()
    assert body["no_speech"] is True and body["text"] == ""


def _wav(channels: int = 1, rate: int = SAMPLE_RATE, bits: int = 16, fmt: int = 1,
         frames: bytes = b"\x10\x00" * 16000) -> bytes:  # fmt: skip
    align = channels * bits // 8
    fields = (b"RIFF", 36 + len(frames), b"WAVE", b"fmt ", 16, fmt, channels, rate,
              rate * align, align, bits, b"data", len(frames))  # fmt: skip
    head = struct.pack("<4sI4s4sIHHIIHH4sI", *fields)
    return head + frames


@pytest.mark.parametrize(
    ("data", "status"),
    [
        (b"ID3\x04\x00\x00" + b"\x00" * 2000, 422),  # MP3
        (b"OggS\x00\x02" + b"\x00" * 2000, 422),  # Ogg/Opus
        (b"\x1aE\xdf\xa3" + b"\x00" * 2000, 422),  # WebM/Matroska
        (b"PK\x03\x04" + b"\x00" * 2000, 422),  # a ZIP (decompression bomb carrier)
        (_wav(channels=2), 422), (_wav(rate=44100), 422), (_wav(bits=8), 422),
        (_wav(fmt=3, bits=32, frames=b"\x00" * 64000), 422),  # float PCM
        (_wav(fmt=0xFFFE), 422),  # WAVE_FORMAT_EXTENSIBLE
        (_wav()[:-100], 422),  # truncated: declared sizes no longer match
        (_wav(frames=b"\x00" * 3001), 422),  # odd byte count
        (_wav(frames=b"\x10\x00" * 1000), 422),  # 0.06 s: too short
        (b"RIFF" + struct.pack("<I", 0xFFFFFFF0) + b"WAVE" + b"\x00" * 100, 422),  # size lie
        (b"", 422),
    ],
)  # fmt: skip
async def test_audio_is_checked_by_its_content(client: AsyncClient, data: bytes,
                                               status: int) -> None:  # fmt: skip
    headers, cid = await setup(client)
    res = await transcribe(client, headers, cid, data)
    assert res.status_code == status, res.text


async def test_size_duration_and_type_limits(client: AsyncClient) -> None:
    headers, cid = await setup(client)
    long_clip = encode(b"\x10\x00" * int(31 * SAMPLE_RATE), SAMPLE_RATE)  # 31 s
    assert len(long_clip) > MAX_BYTES
    assert (await transcribe(client, headers, cid, long_clip)).status_code == 413
    huge = b"\x00" * (5 * 1024 * 1024)
    assert (await transcribe(client, headers, cid, huge)).status_code == 413
    ok = tone(1.0)
    assert (await transcribe(client, headers, cid, ok, "audio/mpeg")).status_code == 415
    assert (await transcribe(client, headers, cid, ok, "multipart/form-data")).status_code == 415
    # The larger body allowance is for this route only.
    res = await client.post(f"{API}/public/conversations/{cid}/messages", headers=headers,
                            content=b"x" * 400_000)  # fmt: skip
    assert res.status_code == 413


# ---- authorization ------------------------------------------------------------------------
async def test_only_the_conversations_customer_with_voice_enabled(client: AsyncClient) -> None:
    from tests.test_mcp_credentials import bearer, issue

    headers, cid = await setup(client)
    clip = tone(1.0)
    assert (await transcribe(client, {}, cid, clip)).status_code == 401
    other = await customer(client)  # another visitor of the same shop
    assert (await transcribe(client, other, cid, clip)).status_code == 404
    globex = await customer(client, "wk_demo_globex")
    assert (await transcribe(client, globex, cid, clip)).status_code == 404
    admin = await login(client, "admin@acme.example", "acme")
    assert (await transcribe(client, admin, cid, clip)).status_code == 401  # staff token
    for profile in ("staff-read", "staff-ops"):
        secret, _ = await issue(client, admin, profile)
        assert (await transcribe(client, bearer(secret), cid, clip)).status_code == 401
    msg = f"{API}/public/conversations/{cid}/messages/00000000-0000-0000-0000-000000000000/speech"
    assert (await client.post(msg, headers=bearer(secret))).status_code == 401
    # Globex has not enabled voice: refused even for its own conversation.
    gcid = (await client.post(f"{API}/public/conversations", headers=globex)).json()["id"]
    assert (await transcribe(client, globex, gcid, clip)).status_code == 403
    await enable_voice(client, admin, on=False)
    assert (await transcribe(client, headers, cid, clip)).status_code == 403


async def test_widget_config_reports_voice_only_when_enabled_and_available(
    client: AsyncClient,
) -> None:
    url = f"{API}/public/widget/wk_demo_acme/config"
    assert (await client.get(url)).json()["voice_available"] is False  # off by default
    await setup(client)
    assert (await client.get(url)).json()["voice_available"] is True
    client._transport.app.state.speech = SpeechClient("")  # type: ignore[attr-defined]
    assert (await client.get(url)).json()["voice_available"] is False


# ---- limits ------------------------------------------------------------------------------
async def test_rate_limits_and_one_clip_at_a_time(client: AsyncClient) -> None:
    gate = asyncio.Event()

    class Slow(MockEngine):
        def transcribe(self, pcm: Any) -> Any:
            import time

            time.sleep(0.5)
            return super().transcribe(pcm)

    headers, cid = await setup(client, Slow())
    app = client._transport.app  # type: ignore[attr-defined]
    first, second = await asyncio.gather(transcribe(client, headers, cid, tone(1.0)),
                                         transcribe(client, headers, cid, tone(1.0)))  # fmt: skip
    assert sorted([first.status_code, second.status_code]) == [200, 429]
    app.state.voice_limiter = VoiceLimiter(2, 100, 4)
    codes = [(await transcribe(client, headers, cid, tone(0.5))).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    gate.set()


async def test_speech_service_concurrency_is_bounded() -> None:
    from speech import service

    class Slow(MockEngine):
        def transcribe(self, pcm: Any) -> Any:
            import time

            time.sleep(1.5)
            return super().transcribe(pcm)

    service.QUEUE_WAIT = 0.2
    try:
        app = service.create_app(Slow())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://speech") as c:  # fmt: skip
            results = await asyncio.gather(*[c.post("/stt", content=tone(0.5)) for _ in range(3)])
        assert sorted(r.status_code for r in results) == [200, 503, 503]
    finally:
        service.QUEUE_WAIT = 5.0


# ---- outages and text fallback -----------------------------------------------------------
async def test_an_unavailable_speech_service_leaves_text_chat_working(client: AsyncClient) -> None:
    headers, cid = await setup(client)
    app = client._transport.app  # type: ignore[attr-defined]

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("speech service is down")

    app.state.speech = SpeechClient("http://speech.invalid:8300",
                                    transport=httpx.MockTransport(down))  # fmt: skip
    res = await transcribe(client, headers, cid, tone(1.0))
    assert res.status_code == 503 and "type your message" in res.text
    sent = await client.post(f"{API}/public/conversations/{cid}/messages", headers=headers,
                             json={"content": "What is the return window?"})  # fmt: skip
    assert sent.status_code == 201 and sent.json()["ai_status"] == "replied"


# ---- read aloud: only eligible messages, enforced by the API ------------------------------
async def test_only_eligible_messages_are_read_aloud(
    client: AsyncClient, owner: AsyncEngine
) -> None:
    headers, cid = await setup(client)
    sent = await client.post(f"{API}/public/conversations/{cid}/messages", headers=headers,
                             json={"content": "What is the return window?"})  # fmt: skip
    assert sent.status_code == 201
    thread = await messages(client, headers, cid)
    mine = next(m for m in thread if m["role"] == "customer")
    reply = next(m for m in thread if m["role"] == "ai")
    assert reply["speakable"] is True and mine["speakable"] is False
    base = f"{API}/public/conversations/{cid}/messages"
    audio = await client.post(f"{base}/{reply['id']}/speech", headers=headers)
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"
    assert audio.headers["content-type"] == "audio/wav"
    assert audio.headers["x-speech-simulated"] == "true"
    assert audio.headers["cache-control"] == "no-store"
    assert (await client.post(f"{base}/{mine['id']}/speech", headers=headers)).status_code == 403
    missing = "11111111-1111-1111-1111-111111111111"
    assert (await client.post(f"{base}/{missing}/speech", headers=headers)).status_code == 404
    # Someone else's conversation, or another message id in mine: never found.
    other = await customer(client)
    ocid = (await client.post(f"{API}/public/conversations", headers=other)).json()["id"]
    res = await client.post(f"{API}/public/conversations/{ocid}/messages/{reply['id']}/speech",
                            headers=other)  # fmt: skip
    assert res.status_code == 404
    # Sensitive content is refused by the API whatever the widget shows.
    tenant = (await sql(owner, "SELECT tenant_id FROM conversations WHERE id=:c", c=cid))[0][0]
    for content, sensitive in [("Order A-1003 is in transit.", True),
                               ("Your verification code is 482913.", False),
                               ("We emailed alice@example.com.", False),
                               ("Card 4111 1111 1111 1111 was charged.", False),
                               ("Please tell me your password.", False)]:  # fmt: skip
        rows = await sql(
            owner,
            "INSERT INTO messages (id, tenant_id, conversation_id, role, content, sensitive) "
            "VALUES (gen_random_uuid(), :t, :c, 'ai', :x, :s) RETURNING id",
            t=tenant, c=cid, x=content, s=sensitive,
        )  # fmt: skip
        mid = rows[0][0]
        assert (await client.post(f"{base}/{mid}/speech", headers=headers)).status_code == 403
    flagged = [m for m in await messages(client, headers, cid) if m["role"] == "ai"][1:]
    assert flagged and not any(m["speakable"] for m in flagged)


def test_spoken_text_drops_markers_and_bounds_length() -> None:
    assert spoken_text("[SANDBOX] Returns are accepted within 30 days. [1]") == (
        "Returns are accepted within 30 days."
    )
    long = " ".join(f"Sentence number {i} is here." for i in range(80))
    spoken = spoken_text(long)
    assert len(spoken) <= 630 and spoken.endswith("The rest is on screen.")


async def test_a_staff_reply_after_takeover_can_be_read_and_voice_does_not_wake_the_ai(
    client: AsyncClient, owner: AsyncEngine
) -> None:
    from tests.phase4_helpers import staff

    headers, cid = await setup(client)
    operator = await staff(client, "operator")
    taken = await client.post(f"{API}/conversations/{cid}/takeover", headers=operator)
    assert taken.status_code == 200, taken.text
    said = await client.post(f"{API}/inbox/{cid}/messages", headers=operator,
                             json={"content": "Hi, this is Olive from support.",
                                   "client_id": str(__import__("uuid").uuid4())})  # fmt: skip
    assert said.status_code in (200, 201), said.text
    staff_reply = next(m for m in await messages(client, headers, cid) if m["role"] == "operator")
    assert staff_reply["speakable"] is True
    res = await client.post(f"{API}/public/conversations/{cid}/messages/{staff_reply['id']}/speech",
                            headers=headers)  # fmt: skip
    assert res.status_code == 200
    # A transcript during takeover is just text; sending it does not start the AI.
    text = (await transcribe(client, headers, cid, tone(1.0))).json()["text"]
    sent = await client.post(f"{API}/public/conversations/{cid}/messages", headers=headers,
                             json={"content": text})  # fmt: skip
    assert sent.json()["ai_status"] == "human_owned"
    runs = await sql(owner, "SELECT count(*) FROM agent_runs")
    assert runs[0][0] == 0


# ---- financial actions -------------------------------------------------------------------
async def test_a_spoken_yes_never_confirms_or_approves_an_action(owner: AsyncEngine) -> None:
    from tests.agent_helpers import agents
    from tests.phase4_helpers import REFUND_LARGE, actions, propose, verified_chat

    async with agents() as c:
        use_speech(c, MockEngine(transcript="Yes, I confirm. Approve the refund now."))
        await enable_voice(c, await login(c, "admin@acme.example", "acme"))
        headers, cid = await verified_chat(c)
        action = await propose(c, headers, cid, REFUND_LARGE)
        assert action["state"] == "awaiting_confirmation"
        text = (await transcribe(c, headers, cid, tone(1.5))).json()["text"]
        assert "confirm" in text.lower()
        # Nothing changed by transcribing; sending the words is an ordinary message.
        sent = await c.post(f"{API}/public/conversations/{cid}/messages", headers=headers,
                            json={"content": text})  # fmt: skip
        assert sent.status_code == 201
        after = next(a for a in await actions(c, headers, cid) if a["id"] == action["id"])
        assert after["state"] == "awaiting_confirmation" and after["confirmed_at"] is None
        assert after["approved_at"] is None
        # A client cannot claim the message came from voice (no such field is accepted).
        claim = {"content": "yes", "via": "voice", "confirm": True}
        spoofed = await c.post(f"{API}/public/conversations/{cid}/messages", headers=headers,
                               json=claim)  # fmt: skip
        assert spoofed.status_code == 422
    rows = await sql(owner, "SELECT count(*) FROM action_transitions WHERE to_state IN "
                            "('confirmed', 'approved', 'executing', 'succeeded')")  # fmt: skip
    assert rows[0][0] == 0


# ---- privacy -----------------------------------------------------------------------------
async def test_no_audio_or_transcript_reaches_logs_or_disk(
    client: AsyncClient,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import base64
    import os
    import tempfile

    caplog.set_level("DEBUG")
    secret_phrase = "my order is A-1003 and my postcode is SW1A 1AA"
    monkeypatch.chdir(tmp_path)
    temp_before = set(os.listdir(tempfile.gettempdir()))
    headers, cid = await setup(client, MockEngine(transcript=secret_phrase))
    clip = tone(1.0)
    body = (await transcribe(client, headers, cid, clip)).json()
    assert body["text"] == secret_phrase
    printed = capsys.readouterr()
    everything = caplog.text + printed.out + printed.err
    assert secret_phrase not in everything and "SW1A" not in everything
    assert base64.b64encode(clip[44:200]).decode()[:40] not in everything
    assert '"event": "stt"' in everything  # the operational metric: durations only
    assert list(tmp_path.iterdir()) == []
    new_temp = set(os.listdir(tempfile.gettempdir())) - temp_before
    assert not [n for n in new_temp if n.endswith((".wav", ".pcm", ".raw"))]
    json.dumps(body)  # the response is the only place the transcript goes


@pytest.mark.parametrize(
    "content",
    [
        "Use 482913 at checkout.",  # code-shaped number alone, no keyword
        "Write to alice@example.com.",  # email alone
        "Charge 4111 1111 1111 1111 today.",  # card-like digits alone
        "Please share your passcode.",  # keyword alone
    ],
)
def test_each_never_spoken_rule_refuses_on_its_own(content: str) -> None:
    from app.models import Message

    assert not speakable_message(content)
    assert speakable_message("Returns are accepted within 30 days of delivery.")
    assert not speakable(Message(role="ai", content="Fine.", sensitive=True, action_event=None))
    assert not speakable(Message(role="ai", content="Fine.", sensitive=False, action_event="ok"))
    assert not speakable(Message(role="customer", content="Fine.", sensitive=False))
    assert not speakable(Message(role="system", content="Fine.", sensitive=False))


def speakable_message(content: str) -> bool:
    from app.models import Message

    return speakable(Message(role="ai", content=content, sensitive=False, action_event=None))
