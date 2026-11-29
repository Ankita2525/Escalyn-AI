"""Speech engines. `SherpaEngine` runs the real local models; `MockEngine` is a labelled,
deterministic stand-in for tests (refused when ENV=production)."""

import math
import os
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from speech import wav

MODELS = Path(os.environ.get("SPEECH_MODELS_DIR", "/srv/speech-models"))
SILENCE_RMS = 0.004  # below this the clip is silence, whatever the models say
MAX_TTS_CHARS = 600


@dataclass
class Transcript:
    text: str
    no_speech: bool
    stt_ms: int


@dataclass
class Speech:
    wav: bytes
    seconds: float
    tts_ms: int


class Engine(Protocol):
    name: str
    simulated: bool

    def transcribe(self, pcm: wav.Pcm) -> Transcript: ...
    def synthesize(self, text: str) -> Speech: ...


def _floats(samples: bytes) -> Any:
    import numpy as np

    return np.frombuffer(samples, dtype="<i2").astype(np.float32) / 32768.0


@dataclass
class SherpaEngine:
    """Whisper base.en (int8) for STT, Silero VAD to ignore silence and noise, and the Piper
    LJSpeech voice for TTS. Models load once; 2 threads each (see docker-compose cpus)."""

    name: str = "sherpa-onnx"
    simulated: bool = False
    threads: int = 2
    _asr: Any = field(default=None, repr=False)
    _tts: Any = field(default=None, repr=False)
    _vad_config: Any = field(default=None, repr=False)

    def load(self) -> None:
        import sherpa_onnx as so

        w = MODELS / "whisper-base.en"
        self._asr = so.OfflineRecognizer.from_whisper(
            encoder=str(w / "base.en-encoder.int8.onnx"),
            decoder=str(w / "base.en-decoder.int8.onnx"),
            tokens=str(w / "base.en-tokens.txt"), num_threads=self.threads,
            language="en", task="transcribe",
        )  # fmt: skip
        v = MODELS / "ljspeech"
        self._tts = so.OfflineTts(so.OfflineTtsConfig(
            model=so.OfflineTtsModelConfig(
                vits=so.OfflineTtsVitsModelConfig(
                    model=str(v / "en_US-ljspeech-medium.onnx"), tokens=str(v / "tokens.txt"),
                    data_dir=str(v / "espeak-ng-data")),
                num_threads=self.threads, provider="cpu"),
            max_num_sentences=1))  # fmt: skip
        config = so.VadModelConfig()
        config.silero_vad.model = str(MODELS / "silero_vad.onnx")
        config.silero_vad.min_speech_duration = 0.25
        config.sample_rate = wav.SAMPLE_RATE
        self._vad_config = config

    def _has_speech(self, samples: Any) -> bool:
        import sherpa_onnx as so

        vad = so.VoiceActivityDetector(self._vad_config, buffer_size_in_seconds=wav.MAX_SECONDS)
        window = self._vad_config.silero_vad.window_size
        for start in range(0, len(samples), window):
            vad.accept_waveform(samples[start : start + window])
        vad.flush()
        return not vad.empty()

    def transcribe(self, pcm: wav.Pcm) -> Transcript:
        started = time.monotonic()
        if wav.rms(pcm.samples) < SILENCE_RMS:
            return Transcript("", True, int((time.monotonic() - started) * 1000))
        samples = _floats(pcm.samples)
        if not self._has_speech(samples):  # background noise: Whisper would invent words
            return Transcript("", True, int((time.monotonic() - started) * 1000))
        stream = self._asr.create_stream()
        stream.accept_waveform(wav.SAMPLE_RATE, samples)
        self._asr.decode_stream(stream)
        text = " ".join(stream.result.text.split())[:1000]
        return Transcript(text, not text, int((time.monotonic() - started) * 1000))

    def synthesize(self, text: str) -> Speech:
        import numpy as np

        started = time.monotonic()
        audio = self._tts.generate(text[:MAX_TTS_CHARS], sid=0, speed=1.0)
        if not audio.sample_rate or not len(audio.samples):
            raise RuntimeError("synthesis produced no audio")
        pcm = (np.clip(np.asarray(audio.samples, dtype=np.float32), -1, 1) * 32767).astype("<i2")
        elapsed = int((time.monotonic() - started) * 1000)
        return Speech(wav.encode(pcm.tobytes(), audio.sample_rate), len(pcm) / audio.sample_rate,
                      elapsed)  # fmt: skip


@dataclass
class MockEngine:
    """SIMULATED speech for tests and development: a fixed transcript for any non-silent
    clip, and a short tone instead of a voice. Every response says simulated=true."""

    transcript: str = "What is the return window?"
    name: str = "mock"
    simulated: bool = True

    def transcribe(self, pcm: wav.Pcm) -> Transcript:
        silent = wav.rms(pcm.samples) < SILENCE_RMS
        return Transcript("" if silent else self.transcript, silent, 1)

    def synthesize(self, text: str) -> Speech:
        rate, seconds = 16_000, min(0.2 + len(text) / 200, 2.0)
        n = int(rate * seconds)
        tone = b"".join(struct.pack("<h", int(3000 * math.sin(2 * math.pi * 440 * i / rate)))
                        for i in range(n))  # fmt: skip
        return Speech(wav.encode(tone, rate), seconds, 1)


def build() -> Engine:
    kind = os.environ.get("SPEECH_ENGINE", "sherpa")
    if kind == "mock":
        if os.environ.get("ENV", "development") == "production":
            raise SystemExit("SPEECH_ENGINE=mock is refused when ENV=production")
        return MockEngine(transcript=os.environ.get("SPEECH_MOCK_TRANSCRIPT",
                                                    MockEngine.transcript))  # fmt: skip
    engine = SherpaEngine()
    engine.load()
    return engine
