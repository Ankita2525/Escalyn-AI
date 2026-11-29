# Voice (Phase 8C): push-to-talk input and read-aloud replies

Local, turn-based voice for the customer widget. Speech is turned into text and replies are
spoken **on this deployment's own speech service** (open-source models, no cloud speech API,
no paid service, no telephony). Voice is a layer around the existing conversation: a
transcript becomes a message **only when the customer presses Send**, and then goes through
exactly the same pipeline, quotas, guards, verification, confirmation and approval rules as
typed text.

Status: implemented and verified locally (sandbox). Not production-ready. Measurements and
evidence: private development record.

## 1. How it works

```mermaid
sequenceDiagram
  participant C as Customer (widget, push-to-talk)
  participant A as API (customer token, ownership, limits)
  participant S as speech container (internal network only)
  participant P as existing message pipeline (agents, guards, actions)
  C->>C: consent (first time) → Speak → red indicator → Stop (≤ 30 s)
  C->>A: POST …/voice/transcribe (16 kHz mono WAV, in memory)
  A->>A: tenant voice on? own conversation? WAV checked byte by byte; rate + concurrency limits
  A->>S: POST /stt (internal)
  S-->>A: text (or "no speech": silence/noise never become words)
  A-->>C: text → put into the message box (NOT sent)
  C->>C: customer reads, corrects (e.g. an order number), presses Send
  C->>A: POST …/messages (the normal route)
  A->>P: same as typed text
  P-->>C: reply text (+ action cards as today)
  C->>A: Listen → POST …/messages/{id}/speech
  A->>A: is this message speakable? (backend rule, not the widget)
  A->>S: POST /tts (cleaned text, ≤ 600 chars)
  S-->>C: WAV → played with Web Audio; Pause / Resume / Stop; text stays on screen
```

```mermaid
flowchart LR
  subgraph Browser
    W["widget iframe<br/>web/components/widget/voice-controls.tsx<br/>web/lib/voice.ts"]
  end
  subgraph Compose
    API["api<br/>app/api/v1/voice.py"]
    SP["speech<br/>backend/speech/ (sherpa-onnx)<br/>no DB, no secrets, no internet"]
    DB[("db")]
  end
  W -- "customer token" --> API
  API -- "speech_rpc (internal)" --> SP
  API --> DB
```

## 2. Models and licences (selected after measurement)

| Part | Choice | Licence | Size | Why |
|---|---|---|---|---|
| Runtime | **sherpa-onnx 1.13.8** (+ sherpa-onnx-core 1.13.8, ONNX Runtime inside) | Apache-2.0 | ~40 MB installed | one pinned package for STT, VAD and TTS; native wheels for macOS arm64 and Linux aarch64 (Python 3.12) |
| Speech-to-text | **Whisper `base.en`**, int8 ONNX export (k2-fsa) | MIT (OpenAI weights) | 160 MB | 10–13 % WER on the synthetic fixture set (three-round averages in the container; 6 % in one Mac run) vs 20–26 % for `tiny.en`; ~0.3 s per clip |
| Voice activity | **Silero VAD** | MIT | 0.6 MB | silence and background noise are reported as "no speech" instead of invented words |
| Text-to-speech | **Piper `en_US-ljspeech-medium`** (VITS) | voice trained on LJ Speech (public domain) | 64 MB | fast (~0.13 s), offline; the training data is public domain, but the voice's own licence is not stated at the pinned source (see THIRD_PARTY_NOTICES.md) |
| Phonemizer data | eSpeak NG data (bundled with the voice) | **GPL-3.0** | 18 MB | needed by Piper voices; used locally, not redistributed in our source package |

Considered and not chosen: sherpa-onnx **2.0.x** (no built-in phonemizer for Piper voices any
more; text-to-speech failed in a probe), **faster-whisper** (pulls CTranslate2, PyAV/FFmpeg,
tokenizers), **piper-tts 1.8** (GPL-3.0 package), **kokoro-onnx** (~300 MB, phonemizer + eSpeak),
the **Lessac** Piper voice (Blizzard dataset licence restricts use), browser `SpeechRecognition`
(may send audio to the browser vendor's servers), all hosted/paid APIs.

Provenance: every model file is listed in `backend/speech/models.lock` with its sha256, size
and source URL **pinned to a commit**; `backend/speech/fetch_models.py` refuses any mismatch.
Python packages: `backend/speech/requirements.txt` (hash-locked, `pip --require-hashes`). Models
are downloaded only while building the image; the running container has no network.

Disk and memory (measured): image 774 MB (models 243 MB); peak RSS ~600–640 MB with all models
loaded; container limits 1.5 GB RAM, 2 CPUs.

## 3. Setup and start

    make up             # now also builds and starts the `speech` service (first build ~2-3 min)
    make voice-smoke    # real local STT/TTS inside the image, networking disabled

Then, as an admin: **Chat widget → "Voice input and read-aloud"** (off by default) → Save. The
shop page must allow the widget to ask for the microphone:

    <script src="https://YOUR-ESCALYN-HOST/embed.js" data-widget-key="wk_..."
            data-allow-microphone="true" async></script>

and its own `Permissions-Policy` must not block it (a frame can only inherit a feature its page
has): either no header for `microphone`, or `microphone=(self "https://YOUR-ESCALYN-HOST")`. The
demo shop (`/store`) is set up this way.

The API starts and text chat works **without** the speech service (no dependency between them):
voice controls then report "Voice is unavailable right now. Please type your message."

## 4. Microphone permission (what the customer sees)

1. First use: an in-widget notice explains that recording happens only while the red indicator
   is on, that audio goes to the shop's own server, is turned into text and is not stored, that
   the text can be edited before sending, and that voice never confirms a request. **Allow
   microphone** / **Not now**. The choice is remembered for that widget in the browser.
2. The browser's own permission prompt (cross-origin iframes need the shop's opt-in above).
3. Denied, no device or unsupported browser: a clear message; typing keeps working.

## 5. Audio lifecycle and privacy (what is and is not kept)

- **Browser:** captured only between Speak and Stop/Cancel (30 s hard limit, automatic stop);
  held in memory; the microphone track is stopped immediately (the browser's indicator goes
  off); Cancel discards the clip without sending it.
- **API:** reads the clip into memory (body capped at 30 s of audio, ~960 KB, on this route
  only), validates it, forwards it on the internal network, and drops it. Never written to
  disk, the database or logs.
- **Speech service:** processes in memory, returns text, drops the audio. Read-only filesystem
  (a 16 MB `/tmp` tmpfs exists but is not used for audio); logs only `{event, outcome, seconds,
  stt_ms}` — never text or audio.
- **Transcript:** returned to the widget only. It becomes stored data **only if the customer
  sends it**, as an ordinary message (same retention as typed text).
- **Synthesized speech:** generated per request from an existing message, returned with
  `Cache-Control: no-store`, not stored server-side.
- Operational metrics: clip duration, transcription/synthesis latency and outcome category in
  logs (`voice_stt`, `voice_tts`, speech service `stt`/`tts` events).

Not guaranteed: what the customer's browser or operating system does with microphone access
outside this page; swap/core files of the host OS; Docker's own logging of container stdout
(which contains no audio or text).

## 6. What can be read aloud (enforced by the API)

Only assistant (`ai`) and support-agent (`operator`) messages of the customer's **own**
conversation, and only if the message:
- is not marked `sensitive` (verified account data such as order status or tracking),
- is not an action result (refund/cancellation outcomes, amounts),
- contains no 6-digit code, email address, card-like digit run, or credential/payment words.
Text is cleaned (no citation markers or sandbox labels) and capped at 600 characters (cut at a
sentence; "The rest is on screen."). There is no endpoint that speaks arbitrary text. Nothing is
read aloud automatically.

## 7. Security boundaries

Voice never bypasses: customer authentication and verification, tenant isolation, ownership,
grounding, policies, confirmation, approval, quotas, takeover, MCP restrictions.
- A spoken "yes/confirm/approve" is just text in the box; even if sent, it is an ordinary
  message. Actions still need the **Confirm** tap (and manager approval where required).
- The client cannot mark a message as "voice" (no such field; extra fields are rejected).
- Transcribed text is untrusted customer input, like typing.
- MCP credentials are staff credentials; customer voice routes refuse them (401).
- Speech service: internal network only (`speech_rpc`), no database, no secrets, no internet,
  read-only, non-root, no capabilities, one inference at a time (others wait ≤ 5 s → 503).
  Residual: Docker networks are not one-way, so it can reach the API — as an anonymous client,
  like any browser (checked by `make voice-isolation`).
- Limits: per session 6 transcriptions / 12 syntheses per minute and one at a time; per tenant
  60 / 120 per minute and 4 concurrent (in process, like the live-stream limits).

## 8. Troubleshooting

| Symptom | Check |
|---|---|
| No Speak button | Voice enabled in Chat widget settings? `speech` running (`docker compose ps speech`)? `SPEECH_RPC_URL` set for `api`? |
| "Microphone access was blocked" | Browser site settings; the shop's `data-allow-microphone="true"`; the shop's Permissions-Policy must include `self` and the widget origin |
| "Voice is unavailable right now" | `docker compose logs speech`; service busy (one inference at a time) or down |
| Transcript wrong (often numbers: "a 1003") | Expected sometimes: correct it in the box before sending |
| "We didn't hear any speech" | Microphone muted or too quiet; silence and noise are rejected on purpose |
| No Listen button on a reply | It contains account data, a code, an email or similar, or is an action result |
| First request slow | Models load on the first request (~2 s) |

## 9. Limitations

- **Physical microphone: tested once, by the owner, in Chrome on a Mac only (§10).** Automated
  browser tests use Chrome's fake microphone with synthetic speech and the accuracy figures come
  from synthetic (TTS-generated) clips. Safari, phones, other voices, accents and rooms are untested.
- English only (`base.en`). Order numbers are often heard as "a 1003" / "a 1000 in 2": the
  customer must correct them; the API does not guess.
- Turn-based push-to-talk; no streaming, no full-duplex, no barge-in detection by voice (Speak
  or Stop stop playback).
- `ScriptProcessorNode` capture (deprecated web API, still supported by Chrome/Safari/Firefox).
- In-process voice limits (per API process).
- eSpeak NG data is GPL-3.0 (local use; review before redistributing images).

## 10. Manual microphone verification: COMPLETED by the owner (2026-11-28)

Performed personally by the project owner in **Google Chrome on a Mac with a physical
microphone**, against the running stack with the labelled mock LLM, as Acme's demo shop
(`http://127.0.0.1:3000/store`, embedded cross-origin widget). Reported by the owner; I did not
observe it. **All 12 checks passed:**

| # | Check | Result |
|---|---|---|
| 1 | Microphone consent and physical recording | passed |
| 2 | Speech-to-text with the owner's own voice | passed |
| 3 | Transcript preview and editing | passed |
| 4 | No automatic message submission | passed |
| 5 | Explicit Send | passed |
| 6 | Audible text-to-speech playback | passed |
| 7 | Pause, Resume, Stop | passed |
| 8 | Starting a recording interrupts playback | passed |
| 9 | Recording cancellation | passed |
| 10 | Sensitive data: verified as Bob, order A-2002 retrieved, **no Listen button** on the account-data reply | passed |
| 11 | Microphone permission denial: clear error | passed |
| 12 | Speech-service outage: container stopped, voice-unavailable message shown, a typed message was still answered; container restarted and healthy | passed |

Accuracy: the first transcription differed from what was intended; in the owner's assessment
this was due to how the sentence was spoken, and no reproducible recognition defect was found.
**This is not a claim of accurate recognition in general**: only one person, one microphone and
one browser (Chrome) were tested; Safari, phones, other voices, accents and noisy rooms were not.
