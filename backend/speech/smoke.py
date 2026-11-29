"""Real local inference smoke test (Phase 8C), run inside the speech container:

    docker compose run --rm --no-deps speech python -m speech.smoke [--fixtures /out]

Synthesizes a small, documented sentence set with the local TTS (Piper LJSpeech voice:
synthetic speech, no personal recording), converts it to the widget's input format (16 kHz
mono PCM WAV), transcribes it with the local STT, and reports word error rate, latencies and
peak memory. Also checks that silence and noise are reported as "no speech". Prints no audio.
With --fixtures DIR it also writes the WAV clips used by the voice browser test."""

import argparse
import re
import resource
import time
from pathlib import Path

import numpy as np

from speech import wav
from speech.engine import SherpaEngine

SENTENCES = [
    "What is the return window?",
    "How long does a refund take?",
    "Can you track my order A-1003?",
    "I want to talk to a human.",
    "My standing desk arrived damaged, please refund it.",
    "Please cancel my order A-1002.",
    "Do you offer a student discount?",
    "Yes, I confirm the refund.",
]
FIXTURES = {"question": SENTENCES[0], "confirm": SENTENCES[7]}


def words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower().replace("-", " ")).split()


def wer(ref: str, hyp: str) -> tuple[int, int]:
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
    return d[len(h)], len(r)


def to_widget_wav(data: bytes) -> wav.Pcm:
    import io
    import wave as stdwave

    with stdwave.open(io.BytesIO(data)) as w:
        rate, frames = w.getframerate(), w.readframes(w.getnframes())
    x = np.frombuffer(frames, dtype="<i2").astype(np.float64)
    spectrum = np.fft.rfft(x)  # low-pass below the new Nyquist, as a browser resampler does
    spectrum[np.fft.rfftfreq(len(x), 1 / rate) > 0.95 * wav.SAMPLE_RATE / 2] = 0
    x = np.fft.irfft(spectrum, len(x))
    n = int(len(x) * wav.SAMPLE_RATE / rate)
    y = np.clip(np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x), -32768, 32767)
    y = y.astype("<i2")
    pad = np.zeros(int(0.3 * wav.SAMPLE_RATE), dtype="<i2")  # some quiet, as a person would
    return wav.parse(wav.encode(np.concatenate([pad, y, pad]).tobytes(), wav.SAMPLE_RATE))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", help="write the browser-test WAV clips here")
    args = parser.parse_args()
    started = time.monotonic()
    engine = SherpaEngine()
    engine.load()
    print(f"models loaded in {(time.monotonic() - started) * 1000:.0f} ms")
    errors = total = 0
    stt_times: list[float] = []
    tts_times: list[int] = []
    rounds = 3  # the voice varies each time it speaks: average over several renditions
    for sentence in [s for _ in range(rounds) for s in SENTENCES]:
        spoken = engine.synthesize(sentence)
        pcm = to_widget_wav(spoken.wav)
        t0 = time.monotonic()
        result = engine.transcribe(pcm)
        stt_wall = (time.monotonic() - t0) * 1000
        e, n = wer(sentence, result.text)
        errors, total = errors + e, total + n
        stt_times.append(stt_wall)
        tts_times.append(spoken.tts_ms)
        print(f"{pcm.seconds:4.1f} s | tts {spoken.tts_ms:4d} ms | stt {stt_wall:4.0f} ms | "
              f"word errors {e}/{n} | {sentence!r} -> {result.text!r}")  # fmt: skip
        if args.fixtures:
            for name, text in FIXTURES.items():
                if text == sentence:
                    out = Path(args.fixtures) / f"{name}.wav"
                    out.write_bytes(wav.encode(pcm.samples, wav.SAMPLE_RATE))
    rng = np.random.default_rng(7)
    silence = wav.Pcm(bytes(2 * wav.SAMPLE_RATE * 2), 2.0)
    noise = wav.Pcm((rng.normal(0, 900, 2 * wav.SAMPLE_RATE)).astype("<i2").tobytes(), 2.0)
    quiet = engine.transcribe(silence)
    hiss = engine.transcribe(noise)
    print(
        f"silence -> no_speech={quiet.no_speech} {quiet.text!r}; "
        f"noise -> no_speech={hiss.no_speech} {hiss.text!r}"
    )
    print(f"WER {errors}/{total} = {errors / total:.1%} over {len(SENTENCES)} sentences x {rounds}")
    print(
        f"STT median {np.median(stt_times):.0f} ms, max {max(stt_times):.0f} ms; "
        f"TTS median {np.median(tts_times):.0f} ms, max {max(tts_times)} ms"
    )
    print(f"peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")
    ok = quiet.no_speech and hiss.no_speech and errors / total <= 0.25
    print("voice smoke:", "PASSED" if ok else "FAILED")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
