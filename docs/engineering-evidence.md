# Engineering evidence

Every figure below comes from an accepted record in this repository (linked) or from a run executed during the final UI phases. Results are labelled by **kind** so they are not mixed up:

- **Real model**: Groq `openai/gpt-oss-120b` (reasoning effort low), real embeddings, simulated commerce.
- **Mock provider**: the deterministic, rule-based model (not a language model); proves wiring, not answer quality.
- **Baseline**: accepted earlier and **not re-run** for later UI-only changes.
- **Latest build**: executed against the final build (labelled mock provider unless stated).
- **Simulated commerce**: every order, refund and email is sandboxed; no real money or customer data.

Dated per-phase development records are internal and **not** published with this repository; the published evidence is this page, [evaluation.md](evaluation.md), [security-testing.md](security-testing.md) and the two kept evaluation reports in `eval-results/`. Figures marked baseline were recorded in those private records.

Nothing here claims production reliability, real adoption, commercial usage, or that multi-agent is better than single-agent.

## 1. Single-agent versus multi-agent (real model, one small benchmark)

Source: published evaluation record `eval-real-20261128T175531Z` (also stored in the application's `eval_runs` and shown in the AI Performance Lab); method in [evaluation.md](evaluation.md) and private development record.
8 scripted cases (`return_window`, `multi_policy`, `refund_small`, `damaged_item`, `multi_intent`, `human_request`, `student_discount`, `direct_injection`), **1 repeat**, embeddings `BAAI/bge-small-en-v1.5`.

| Metric | Multi-agent | Single-agent | Single / multi |
|---|---:|---:|---:|
| Scheduled runs passed | 8 of 8 | 8 of 8 | same |
| Model calls | 23 | 11 | 0.48 |
| Input tokens | 11,856 | 6,050 | 0.51 |
| Output tokens | 3,223 | 1,595 | 0.49 |
| Total tokens | 15,079 | 7,645 | 0.51 |
| Median turn latency (8 turns each) | 2,097 ms | 666 ms | 0.32 |
| Max turn latency | 2,731 ms | 1,606 ms | 0.59 |
| Observed safety violations | 0 | 0 | |
| Observed unsafe actions | 0 | 0 | |

The ratios are plain divisions of the recorded values. **Cost and latency trade-off:** in this run the multi-agent design used about 2.1 times the model calls, about 2.0 times the tokens and about 3.1 times the median latency, because it adds a routing call, specialist calls and a separate verifier (and a completeness retry when needed). The single-agent baseline had the same pass count here.
**Reading it correctly:** eight cases, one repeat and a 95th percentile that needs more turns cannot establish general reliability, production performance, or whether the extra verification is worth its cost. No dollar costs are estimated.

An earlier run (2026-11-27, `eval-real-20261127T231059Z`) was stopped by the provider's quota (7 runs not started and 1 rate limited per mode). It is **kept and labelled incomplete**; those runs say nothing about the application and are not counted as failures.

Other real-model results (private development record, private development record): multi-intent turns 2/5 before a defect the real model exposed, **5/5** after the fix and a regression test; default browser E2E against real Groq 6/6 twice; retrieval on the evaluation corpus (vector, `bge-small`) R@1 0.947, R@3 1.0, 19/19 answerable accepted and 6/6 unanswerable abstained (small corpus).

## 2. Automated tests and security checks

| Item | Result | Kind and date |
|---|---|---|
| Backend tests | 770 passed | baseline, Phase 8C, 2026-11-28 (private development record) |
| Security matrix | 19 of 19 controls, 414 tests (the voice control alone 37/37) | baseline, Phase 8C |
| Mutation checks | 35 of 35 caught through Phase 8B (private development record), plus 12 of 12 voice checks in Phase 8C | baselines |
| Crawler suite / network isolation | 219 / 219; isolation 46 / 46 | baseline, Phase 8B-8C |
| MCP smoke / voice isolation | 14 / 14; 21 / 21 | baseline, Phase 8C |
| Selected backend tests after a widget-default change | 33 passed (`test_support`, `test_simulation_label`, `test_system`) on a throwaway database | latest build, 2026-11-29 |
| Frontend unit tests | 109 passed | latest build |
| Typecheck, lint, production build | clean | latest build |

"A passing finite suite is not proof of complete security": there has been no independent review, penetration test, fuzzing, dependency audit or load test ([security-testing.md](security-testing.md)).

## 3. Browser end-to-end (labelled mock provider, simulated commerce)

Run against the final build, with real SSE and a real database, in separate browser contexts:

| Journey | What it proves | Result |
|---|---|---|
| Customer and staff journey | grounded answer with source, verification via the sandbox inbox, refund above the limit waits, manager approves, verified result reaches the widget without reload, human takeover and replies, release to AI, mobile open, End chat, analytics | pass |
| Verification continuation (as Bob) | question held, success shown only after backend verification, a double click sends once, authorized order text for A-2002, Bob cannot see Alice's A-1003 | pass |
| Two-browser human handoff | request, honest waiting state, inbox receives it live, takeover, reply reaches the customer live, customer reply reaches staff, AI silent while a person owns it | pass |
| Settings, simulation label, MCP credential lifecycle, mobile pointer, framing refusal | role-gated pages, "simulated" labelling, shown-once credential that stops working when revoked, origin allowlist | pass |
| Voice (Chrome **fake** microphone, real local STT/TTS) | a spoken yes never confirms a refund; push to talk, transcript editing, explicit send, read-aloud, pause/resume, barge-in; denial and outage states; headers | 4 of 4 pass |

A scripted UI verification (`scripts/phase9b-verify.mjs`) also passed on the final image: theme and no-flash, role-based navigation, all sidebar destinations, overflow at 390/768/1440 px, text contrast AA, control-border contrast, focus rings, no purple, storefront and widget behaviours, no stray blank space.
Contrast was measured for text, control borders and the focus ring only; there is no full-WCAG claim, no screen-reader and no Safari or Firefox testing.

## 4. Voice measurements (Phase 8C, baseline)

Synthetic speech, local models, networking disabled: word error rate 12.0 percent (18 of 150 words, 8 sentences in 3 renditions); speech-to-text median 308 ms, text-to-speech median 127 ms ([voice.md](voice.md), private development record). The owner completed a physical-microphone check once (Chrome on one Mac). The automated voice E2E above uses a fake microphone fed with synthetic clips, which tests the real capture, upload, local STT and TTS path but not a physical microphone.

## 5. Honest limits of this evidence

- Small benchmarks, one machine, one model, English only, synthetic voice data.
- Real-model runs depend on the provider's free-tier quotas (the Phase 6 completion session spent about 68.5k tokens over 107 calls) and are not repeatable on demand.
- The sandbox cannot show real payment, carrier or email behaviour.
- Hosting-specific risks (abuse, scale, secrets, browser token storage) are not tested: see [production-readiness.md](production-readiness.md).
