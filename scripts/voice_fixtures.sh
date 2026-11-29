#!/usr/bin/env bash
# `make voice-fixtures`: synthetic WAV clips for the voice browser test, spoken by the local
# TTS (Piper LJSpeech voice: public-domain dataset; no personal recording). Written to
# web/e2e-voice/fixtures/ (excluded from packages). Runs with networking disabled.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p web/e2e-voice/fixtures
docker compose build speech >/dev/null
docker run --rm --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges:true --memory 1536m --cpus 2 \
  -v "$PWD/web/e2e-voice/fixtures:/out" --user "$(id -u):$(id -g)" \
  escalyn-speech python -m speech.smoke --fixtures /out
ls -l web/e2e-voice/fixtures
