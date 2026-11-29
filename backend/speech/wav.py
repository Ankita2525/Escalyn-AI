"""Strict WAV handling for voice input (Phase 8C). Standard library only.

Only one format is accepted: RIFF/WAVE, PCM (format 1), mono, 16 000 Hz, 16-bit little
endian. The browser records exactly that, so nothing needs decoding: no codec, no
decompression, no external decoder process. The checks read the bytes themselves; a
filename or Content-Type is never trusted."""

import io
import struct
import wave
from dataclasses import dataclass

SAMPLE_RATE = 16_000
MAX_SECONDS = 30.0
MIN_SECONDS = 0.3
HEADER_BYTES = 44
MAX_BYTES = HEADER_BYTES + int(MAX_SECONDS * SAMPLE_RATE) * 2 + 1024  # small slack for chunks
MAX_CHUNKS = 16


class BadAudio(ValueError):
    """The upload is not acceptable audio. The message is safe to show to the customer."""


@dataclass(frozen=True)
class Pcm:
    samples: bytes  # little-endian int16, mono, 16 kHz
    seconds: float


def parse(data: bytes) -> Pcm:
    if len(data) > MAX_BYTES:
        raise BadAudio("The recording is too long (30 seconds at most).")
    if len(data) < HEADER_BYTES:
        raise BadAudio("This is not a WAV recording.")
    riff, declared, form = struct.unpack_from("<4sI4s", data, 0)
    if riff != b"RIFF" or form != b"WAVE":
        raise BadAudio("This is not a WAV recording.")
    if declared + 8 != len(data):
        raise BadAudio("The recording is damaged (its size does not match).")
    offset, fmt, pcm = 12, None, None
    for _ in range(MAX_CHUNKS):
        if offset + 8 > len(data):
            break
        cid, size = struct.unpack_from("<4sI", data, offset)
        body = offset + 8
        if body + size > len(data):
            raise BadAudio("The recording is damaged (a chunk is cut off).")
        if cid == b"fmt ":
            if fmt is not None or size not in (16, 18):
                raise BadAudio("Unsupported WAV format.")
            fmt = struct.unpack_from("<HHIIHH", data, body)
        elif cid == b"data":
            if pcm is not None:
                raise BadAudio("The recording is damaged (two data chunks).")
            pcm = data[body : body + size]
        offset = body + size + (size & 1)  # chunks are word aligned
    else:
        raise BadAudio("The recording has too many sections.")
    if fmt is None or pcm is None:
        raise BadAudio("The recording is damaged (no audio data).")
    audio_format, channels, rate, byte_rate, align, bits = fmt
    if (
        (audio_format, channels, rate, bits) != (1, 1, SAMPLE_RATE, 16)
        or align != 2
        or (byte_rate != SAMPLE_RATE * 2)
    ):
        raise BadAudio("Unsupported audio: 16 kHz mono 16-bit PCM WAV is required.")
    if len(pcm) % 2:
        raise BadAudio("The recording is damaged (half a sample).")
    seconds = len(pcm) / 2 / SAMPLE_RATE
    if seconds > MAX_SECONDS:
        raise BadAudio("The recording is too long (30 seconds at most).")
    if seconds < MIN_SECONDS:
        raise BadAudio("The recording is too short.")
    return Pcm(samples=pcm, seconds=seconds)


def encode(samples: bytes, rate: int) -> bytes:
    """int16 mono PCM -> WAV bytes (for synthesized speech)."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(samples)
    return buffer.getvalue()


def rms(samples: bytes) -> float:
    """Root mean square of int16 samples, 0..1 (cheap silence check)."""
    count = len(samples) // 2
    if not count:
        return 0.0
    values = struct.unpack(f"<{count}h", samples[: count * 2])
    mean_square: float = sum(v * v for v in values) / count
    return float(mean_square**0.5 / 32768)
