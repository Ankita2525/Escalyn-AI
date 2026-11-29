"""Local speech service (Phase 8C): speech-to-text and text-to-speech with sherpa-onnx.

Runs in its own container on an internal network that only the API shares. Imports nothing
from `app`; holds no database URL, credential or secret; has no route to the internet. Audio
is processed in memory only and never written to disk or logged."""
