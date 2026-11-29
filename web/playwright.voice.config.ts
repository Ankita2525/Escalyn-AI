import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

// Voice journey (Phase 8C). Needs `make up` (incl. the speech service) and the synthetic clips
// from `make voice-fixtures`. Chrome's FAKE microphone plays a WAV file: this tests the real
// capture, encoding, upload, local STT and TTS path, but not a physical microphone.
export default defineConfig({ ...base, testDir: "./e2e-voice", timeout: 180_000 });
