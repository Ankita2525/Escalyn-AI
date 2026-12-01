# Third-party notices

The MIT [LICENSE](LICENSE) covers the **original code, documentation and artwork of this project**. It does not relicense anything below. Each third-party component keeps its own licence; install-time packages are fetched from their registries and are not copied into this repository.
This file is a summary prepared from package metadata and the project's own records; it is not legal advice. Check the licence of anything you redistribute.

## Runtime software (summary by licence, from installed package metadata)

| Ecosystem | Licences present | Notes |
|---|---|---|
| Python (backend) | MIT (about 50 packages), BSD-2/3-Clause, Apache-2.0, PSF-2.0, MIT-CMU | FastAPI, SQLAlchemy, Alembic, Pydantic, httpx, structlog, LangGraph, FastEmbed, MCP SDK and their dependencies |
| Python, weak copyleft | **LGPL-3.0**: `psycopg`, `psycopg-binary`, `psycopg-pool`; **MPL-2.0**: `certifi`, `orjson`, `tqdm`, `pathspec` | used unmodified as installed packages (dynamic use); their licences require preserving notices and offering their own source, which their upstream projects do |
| Python, metadata gaps | `py_rust_stemmers` has empty licence metadata but ships an MIT LICENSE file (verified below); `reportlab` reports a BSD-style licence (used only to generate a test PDF) | neither is vendored in this repository |
| JavaScript (web) | MIT (most), Apache-2.0, ISC, BSD-2/3-Clause, BlueOak-1.0.0, 0BSD | Next.js, React, Tailwind CSS, Playwright, Vitest, TypeScript, ESLint |
| JavaScript, notes | **MPL-2.0**: `lightningcss`, `axe-core` (build and test tooling); **LGPL-3.0-or-later**: `@img/sharp-libvips-*` (optional native image library used by Next.js); **CC-BY-4.0**: `caniuse-lite` (browser data used by build tooling, attribution: Can I Use / Alexis Deveria and contributors); **CC0-1.0**: `language-subtag-registry` | build-time or optional; unmodified |

## Models and data (used locally; weights are **not** in this repository)

| Component | Use | Licence (as recorded in `docs/voice.md` and the model manifests) |
|---|---|---|
| sherpa-onnx (+ ONNX Runtime) | local speech runtime | Apache-2.0 |
| Whisper `base.en` (int8 ONNX export) | speech-to-text | MIT (OpenAI weights) |
| Silero VAD | voice-activity detection | MIT |
| Piper `en_US-ljspeech-medium` voice | text-to-speech | voice trained on the LJ Speech dataset (public domain); the voice's own model licence is **not stated at the pinned source** (see "Licence verification") |
| eSpeak NG phonemizer data (bundled with the Piper voice) | phonemization | **GPL-3.0**: used locally inside the speech container, downloaded at image build, **not redistributed** in this repository; see "Licence verification" for the distribution restriction |
| `BAAI/bge-small-en-v1.5` via FastEmbed | embeddings (downloaded at image build) | MIT |
| Groq-hosted `openai/gpt-oss-120b` | optional real-model inference through the provider's API (nothing is bundled) | model released under Apache-2.0; use of the Groq service is subject to Groq's terms |
| PostgreSQL 16 and `pgvector` (container image `pgvector/pgvector:pg16`) | database | PostgreSQL licence; pgvector under the PostgreSQL licence |

Model files are listed with pinned sources and hashes in `backend/speech/models.lock` and are fetched only while building the image.

## Assets in this repository

- Product illustrations, the Escalyn mark, icons and landing-page diagrams are **original work** of this project (MIT).
- Typography uses system font stacks only; no font files are bundled.
- The test fixture website under `scripts/crawl-fixture/` is project-authored sample content. The sample knowledge documents under `backend/app/evals/data/corpus/` are project-authored.
- Synthetic voice test fixtures are generated locally by `make voice-fixtures` and are not committed.
- Screenshots in `docs/images/` show this project's own interface with demo data and the labelled mock model.

## Licence verification (Phase 10B)

| Item | Finding | Status |
|---|---|---|
| `py_rust_stemmers` 0.1.8 (FastEmbed dependency) | The installed wheel ships `dist-info/licenses/LICENSE`: **MIT, Copyright (c) 2024 qdrant**. The upstream repository `qdrant/py-rust-stemmers` is reported by GitHub as MIT. The package's metadata fields (License, classifiers) are empty, so the shipped licence file and upstream repository are the evidence. | Resolved: MIT. Residual: the compiled extension embeds Snowball-algorithm stemming code whose own notices are not in the wheel; not vendored or redistributed here. |
| Piper voice `en_US-ljspeech-medium` at the pinned commit `34f390d13b9edbaa30c339127de0f9c4c5948c90` | The model card at that commit states the training dataset (LJ Speech) is **public domain** and the voice was trained from scratch. The pinned mirror repository (`csukuangfj/vits-piper-en_US-ljspeech-medium`) declares **no licence field** and the card states no separate licence for the weights; the upstream voice collection (`rhasspy/piper-voices`) declares `license: mit` on its Hugging Face card. | **Not fully resolved.** Permissive by upstream declaration and dataset terms, but no explicit licence at the pinned source. Weights are downloaded at image build and are not in this repository. Do not redistribute the weights or an image containing them without confirming the voice's licence with its authors. |
| eSpeak NG (GPL-3.0) | Two forms are involved: the `espeak-ng-data` files shipped inside the Piper voice package (355 files listed in `backend/speech/models.lock`), and eSpeak-related code that appears **compiled into the sherpa-onnx native libraries** (strings found in `libsherpa-onnx-c-api.so` and the Python extension of sherpa-onnx 1.13.8 inside the speech container), even though sherpa-onnx's own package metadata says Apache-2.0. | **Open distribution restriction.** This repository contains only a hash lock and build scripts, not the wheels, data or an image, so publishing the source does not distribute eSpeak NG. **Do not publish or share the speech container image (or any bundle of the wheels and data)** unless you comply with GPL-3.0 for that combination (licence text, corresponding source, no additional restrictions) or replace the phonemizer. The nature of the sherpa-onnx linkage should be confirmed with its maintainers. |
| Whisper `base.en`, Silero VAD, `bge-small-en-v1.5` | MIT, as recorded in `docs/voice.md` and the model manifests | Recorded; weights not in the repository |
| LGPL and MPL-2.0 packages | `psycopg` family (LGPL-3.0), `sharp-libvips` (LGPL-3.0-or-later), `certifi`, `orjson`, `tqdm`, `pathspec`, `lightningcss`, `axe-core` (MPL-2.0) | Installed unmodified from their registries and not vendored here; their notices stay with the packages |

Preserved as required: every third-party component keeps its own licence; nothing above is relicensed under this project's MIT licence.

## Unresolved items (summary)

1. Piper voice weights: no explicit licence at the pinned source (see above).
2. eSpeak NG within the sherpa-onnx runtime: GPL-3.0 obligations if the speech image or its components are ever distributed. Not distributed by this repository.
3. Residual notices inside the `py_rust_stemmers` binary (low risk, not redistributed).

## Product demo film (release asset; not part of the repository tree)

The narrated product film is published as a GitHub release asset, not committed here. It contains third-party audio that is **not** covered by the MIT licence.

| Component | Use | Licence |
|---|---|---|
| "Happy Beats / Business Moves Vol. 12" by Sascha Ende, [ende.app](https://ende.app/en) | background music | [CC BY 4.0](https://ende.app/en/standard-license). Credit: "Music: Sascha Ende, ende.app (CC BY 4.0)". Changes: trimmed, low-pass filtered, lowered in level, faded in and out, ducked under narration |
| Interface sounds by [Kenney](https://kenney.nl) (`click_003`, `bong_001`, `select_008`, `impactGlass_light_001`) | sound effects | CC0 1.0; Kenney states that all assets on its asset pages are public domain CC0; attribution not required |
| [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M), voice `af_heart`, run locally through `kokoro-onnx` (MIT) | AI narration | Apache-2.0 (model card: "Apache-licensed weights"); the model card also acknowledges CC BY audio (Koniwa `tnc`, CC BY 3.0; SIWIS, CC BY 4.0) among its training data. Weights are not in this repository |
| Hyperframes (Apache-2.0) and GSAP | video composition and rendering | their own licences |
