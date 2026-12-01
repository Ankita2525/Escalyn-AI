# Escalyn AI

**Beyond conversations. Intelligent resolutions.**

A multi-tenant, agentic AI customer support and resolution platform. It combines knowledge-grounded conversations, authorized business actions and real-time human collaboration, so that a business can embed one assistant in its website and keep people in control of anything sensitive.

> **Status: an independent engineering portfolio project that runs locally against a simulated ("sandbox") store.** There are no real customers, payments, deployments or production metrics. The build uses passwordless development sign-in and is **not safe to host publicly** as it stands: see [Limitations](#limitations-and-honest-scope) and [production-readiness.md](docs/production-readiness.md).

## Watch the Product Demo

<p align="center">
  <a href="https://github.com/Ankita2525/Escalyn-AI/releases/tag/product-demo-v1">
    <img src="docs/media/product-demo-thumbnail.jpg" alt="Escalyn AI product demo: Beyond conversations. Intelligent resolutions. Click to watch the 91-second film." width="860">
  </a>
</p>

<p align="center">
  <a href="https://github.com/Ankita2525/Escalyn-AI/releases/tag/product-demo-v1"><b>&#9654;&nbsp; Watch the product demo</b></a>
  &nbsp;·&nbsp; 91 seconds · 1080p · narrated · English captions
  &nbsp;·&nbsp; <a href="https://github.com/Ankita2525/Escalyn-AI/releases/download/product-demo-v1/Escalyn-AI-Product-Demo.mp4">MP4 (39 MB)</a>
  &nbsp;·&nbsp; <a href="https://github.com/Ankita2525/Escalyn-AI/releases/download/product-demo-v1/Escalyn-AI-Product-Demo.en.srt">Captions (SRT)</a>
</p>

**Beyond conversations. Intelligent resolutions.**

Escalyn AI brings together multi-agent intelligence, knowledge-grounded reasoning, policy-controlled business actions and real-time human collaboration in a unified customer resolution platform.

**What you will see in the film**

- **Knowledge-grounded customer support:** a policy question answered from the business's own documents, with the cited source one tap away.
- **Identity verification and transactional safeguards:** the assistant verifies the customer, checks order ownership and evaluates policy before it proposes anything.
- **Refund confirmation and manager approval:** a refund on order A-1005 is bound to its exact parameters, confirmed by the customer, held for a manager because it is above the limit, and reported as complete only after the result is re-read.
- **Real-time human collaboration:** a support specialist takes over the conversation and the customer and staff views stay in sync.
- **Multi-agent execution tracing:** the Agent Intelligence Map replays a recorded execution path and lights only the stages that actually ran.
- **Voice interaction and engineering reliability:** voice input, widget customization, knowledge ingestion, MCP access, tenant isolation and the recorded AI Performance Lab, closing with the latest local verification results.

**About the demonstration**

- Every product screen is captured from the running application in an isolated local sandbox with synthetic customers, orders and staff. *Acme Store* is a fictional shop: payments, refunds and email are simulated, and no real money, customers or orders are involved.
- The live captures use the product's labelled **mock model**, so answers and traces are marked as simulated, exactly as the product shows them. The AI Performance Lab segment shows a **recorded real-model benchmark** (8 scripted cases), kept with its own caveat: it is a small scripted run and does not show general reliability.
- The verification figures at the end (backend, frontend, browser and security tests, and a local load run with the external AI mocked) are results from the author's latest local run. They may include work that is not yet in this repository.
- Narration is AI-generated locally with [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) (Apache-2.0), voice `af_heart`. Captions are English.
- **Music:** "Happy Beats / Business Moves Vol. 12" by Sascha Ende, [ende.app](https://ende.app/en), licensed under [CC BY 4.0](https://ende.app/en/standard-license). Changes: trimmed to the film's length, low-pass filtered, lowered in level, faded in and out, and ducked under the narration. Interface sounds by [Kenney](https://kenney.nl) (CC0). The film's music and sound effects are not covered by this repository's MIT licence; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

![Escalyn landing page](docs/images/01-landing.png)

## The problem and the model

Customer support is mostly a few repeated jobs: answer a policy question, look up an order, handle a refund or cancellation, and hand off to a person when it matters. Naive chatbots fail in predictable ways: they invent policy, leak other customers' data, or take an action nobody authorized.

Escalyn is a **B2B platform**. Businesses (tenants) embed a support widget in their own site; their end customers talk to it; their staff work in the Escalyn dashboard.

| Role | Experience |
|---|---|
| End customer (B2C) | A chat widget on the business's website: answers with sources, order tracking after identity verification, refund and cancellation requests with explicit confirmation, optional voice, a path to a human |
| Business staff | Dashboard: inbox with takeover and copilot, approvals, knowledge base, website ingestion, analytics, traces, MCP access, widget configuration |
| Demonstration business | **Acme Store**, a fictional client in the sandbox. Escalyn itself is not an e-commerce product. |

![Acme Store with the embedded Escalyn widget](docs/images/04-widget.png)

## What makes it different

- **The model proposes; code and people decide.** Refunds and cancellations pass a policy engine, a customer confirmation bound to the exact parameters, a manager approval above a limit, an idempotent executor, and an independent re-read of the result before success is reported.
- **Grounded or silent.** Answers must quote a retrieved passage; a separate verifier checks the quote supports the claim; otherwise the assistant says it cannot find an answer.
- **Isolation by construction.** Postgres row-level security on every tenant table, a restricted database role, composite foreign keys, and ownership checks in both the app and the commerce service.
- **Real-time human collaboration.** Customer, AI and staff share one conversation; ownership enforcement stops the AI and a person from answering at once.
- **Honest observability.** An Agent Intelligence Map built only from recorded trace events, and an evaluation lab that keeps scripted results apart from sandbox analytics.

## Architecture at a glance

```mermaid
flowchart LR
  subgraph Browser
    Store["Business website<br/>+ embedded widget"]
    Dash["Staff dashboard"]
  end
  subgraph Compose["Docker Compose (local)"]
    Web["web: Next.js"]
    API["api: FastAPI"]
    Worker["worker: ingestion"]
    Sandbox["sandbox: simulated commerce"]
    Speech["speech: local STT/TTS"]
    Crawl["egress proxy, crawler, crawl runner"]
    DB[("Postgres 16 + pgvector<br/>row-level security")]
  end
  LLM["Model provider<br/>Groq, or the labelled mock"]
  Store --> API
  Dash --> API
  Web -.-> API
  API --> DB
  Worker --> DB
  API --> Sandbox
  API --> Speech
  API --> LLM
  Crawl --> API
```

How one turn is routed (multi-agent mode; each stage is conditional, not every agent runs every time):

```mermaid
flowchart TD
  M([customer message]) --> G[input guard: rules]
  G -->|must reach a person| E[escalation]
  G --> S[supervisor: routes]
  S --> K[knowledge specialist<br/>retrieve, judge, quote]
  S --> T[transaction specialist<br/>look up, propose]
  K -. "separate verifier" .-> R
  T -. "policy engine" .-> R
  K --> R[review]
  T --> R
  R --> Y[synthesize]
  Y --> O[output guard]
  O --> P[publish: ownership and version check]
```

Full detail with sequence diagrams, the action state machine, isolation, real-time, MCP, crawler and voice: **[docs/system-architecture.md](docs/system-architecture.md)**.

## Capabilities

| Area | What it does | Where to read |
|---|---|---|
| Multi-agent orchestration | Supervisor routes to knowledge and transaction specialists (possibly in parallel) with budgets and loop prevention; a single-agent baseline exists for comparison | [multi-agent](docs/multi-agent-architecture.md) |
| RAG and abstention | Hybrid vector and keyword retrieval, an evidence gate, exact-quote grounding, completeness check, verifier | [RAG](docs/rag-pipeline.md) |
| Identity and authorization | Emailed one-time code (in the sandbox, read by staff), customer sessions, ownership checked twice | [workflows §3](docs/business-workflows.md) |
| Transactions | Refunds, cancellations, tracking; policy in code, DB-enforced state machine, idempotency, recovery from unknown outcomes | [workflows](docs/business-workflows.md) |
| Human collaboration | Takeover and release, staff replies, internal notes, copilot drafts, approvals queue, live updates over SSE | [customer and operator experience](docs/customer-operator-experience.md) |
| Voice (off by default) | Push-to-talk and read-aloud with local models; transcript is edited and sent by the customer; never confirms an action | [voice](docs/voice.md) |
| MCP | A local MCP server with revocable, scoped credentials, enforced by the backend | [MCP](docs/mcp.md) |
| Website ingestion | Isolated crawler behind an egress proxy; pages stay internal until an admin publishes the reviewed text | [architecture §8b](docs/architecture.md) |
| Agent Intelligence Map | Execution graph, timeline and replay derived only from recorded trace events | [system-architecture](docs/system-architecture.md#11-observability) |
| AI Performance Lab | Single versus multi-agent benchmark, model usage, latency, tokens, evaluation runs | [engineering-evidence](docs/engineering-evidence.md) |

| | |
|---|---|
| ![Agent Intelligence Map](docs/images/05-agent-intelligence-map.png) | ![AI Performance Lab](docs/images/06-ai-performance-lab.png) |
| ![Manager approval lifecycle](docs/images/07-approval-lifecycle.png) | ![Dashboard](docs/images/02-dashboard.png) |

More screens: [verification continuation](docs/images/10-verification-continuation.png) · [voice recording with live waveform](docs/images/08-voice-recording.png) · [human handoff, customer](docs/images/11-handoff-customer.png) and [staff](docs/images/12-handoff-staff-inbox.png) · [storefront](docs/images/03-storefront.png) · [login](docs/images/13-login.png).
Screenshots use the labelled mock model and simulated commerce.

## Technology

Next.js 16 (App Router) with React 19 and Tailwind CSS 4 · FastAPI, SQLAlchemy (async), Alembic · PostgreSQL 16 with pgvector and row-level security · LangGraph (orchestration and checkpoints) · FastEmbed `BAAI/bge-small-en-v1.5` (embeddings) · Groq `openai/gpt-oss-120b` or a deterministic mock · sherpa-onnx with Whisper `base.en` and Piper (local speech) · MCP Python SDK · Docker Compose · Playwright, Vitest, pytest.

## Repository layout

```
backend/app/        FastAPI app: api/, auth/, modules/{agents,actions,knowledge,crawl,events,support,verification,voice,...}
backend/sandbox/    simulated commerce service (separate DB role and schema)
backend/crawler/    isolated website crawler        backend/speech/  local speech service
backend/mcp_server/ MCP server                      backend/alembic/ migrations (head 0009)
backend/tests/      pytest suite, security matrix   backend/app/evals/ evaluation harness and corpus
web/app/            Next.js: landing, login, dashboard routes, store demo, widget
web/components/ lib/ UI and shared client logic     web/e2e*/ Playwright suites
docs/               architecture, evidence, demo guide, per-phase verification records
scripts/            packaging, doctor, fixtures, verification script
```

## Run it locally

Needs Docker (Desktop or Colima) and `make`. Development extras need uv, Node 22 and pnpm.

```bash
make up                 # creates .env with random secrets, builds, migrates, seeds, starts everything
make sandbox-reset      # restore the demo orders
open http://localhost:3000            # landing page
open http://127.0.0.1:3000/store      # the demo business (use 127.0.0.1: a different origin from the widget)
```

The default model is the **labelled mock** (deterministic rules, no key, not a language model). For real inference add a free Groq key to `.env`
(`LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-120b`, `GROQ_API_KEY=…`; check the provider's current limits) and run `make up`. Real mode sends customer text and public passages to the provider: use sample data only.
Never commit `.env`. `make down` stops the stack; `make reset CONFIRM=delete-all-local-data` permanently deletes the database.

### Demo accounts (development sign-in, no password, local only)

| Role | Sign-in |
|---|---|
| Administrator (Acme) | `admin@acme.example` |
| Support manager (Acme) | `manager@acme.example` |
| Support specialist (Acme) | `operator@acme.example` |
| Administrator (a second organization) | `admin@globex.example` |
| New founder (onboarding) | `founder@new.example` |

Sandbox customers: Alice `alice@example.com` (orders A-1001 to A-1009) and Bob `bob@example.com` (A-2001, A-2002). Verification codes appear in *Customer operations → Sandbox inbox* (no email is sent).
Guided scenarios, 3 and 8 minutes: **[docs/interview-demo-guide.md](docs/interview-demo-guide.md)**.

## Testing and evaluation (summary)

Detailed, dated, and separated into baselines versus latest-build runs in **[docs/engineering-evidence.md](docs/engineering-evidence.md)**. Headline items:

- Recorded real-model benchmark (Groq `openai/gpt-oss-120b`, 8 scripted cases, 1 repeat): both architectures passed 8 of 8 with 0 safety violations; the single-agent baseline used **11** model calls and **7,645** tokens with a **666 ms** median turn, the multi-agent design **23**, **15,079** and **2,097 ms**. This is a small benchmark: it does not show general reliability, production performance or that either design is better.
- Accepted baselines (not re-run for every change): 770 backend tests, a security matrix of 19 controls and 414 tests, 35 and 12 mutation checks caught in two phases.
- Latest UI builds: 109 frontend unit tests and the Playwright journeys (customer and staff, verification continuation, two-browser handoff, voice) pass against the labelled mock provider.

Run them: `make test`, `make security`, `make e2e`, `make e2e-voice`, `make evaluate`, `make compare` (see the Makefile).

## Limitations and honest scope

- **Local sandbox only.** Commerce is simulated; no real money, email or customer data. Development sign-in has no password and is refused when `ENV=production`. Clerk token verification exists but has no web sign-in UI and was tested only with locally generated keys.
- **Not for public hosting as is.** No per-IP abuse limits on development login, uploads and search; the widget is served from the dashboard's origin; session tokens live in browser storage; no deployment hardening, monitoring or independent security review. `make preflight` lists blockers.
- Mock-model answers can quote the wrong passage and are labelled as simulated in the product.
- Voice: English only; physically tested once (Chrome on one Mac); automated accuracy figures use synthetic speech; order numbers are often misheard, so customers review the text first.
- No OCR, no malware scanning of uploads, no JavaScript rendering in the crawler, no damage-photo collection.

What would have to change before hosting this publicly (authentication, session security, abuse prevention, secret management, demo isolation): [docs/production-readiness.md](docs/production-readiness.md) and [docs/deployment.md](docs/deployment.md).

## Documentation map

[System architecture](docs/system-architecture.md) · [Engineering evidence](docs/engineering-evidence.md) · [Interview demo guide](docs/interview-demo-guide.md) · [Production readiness](docs/production-readiness.md) ·
[Architecture (detailed, per component)](docs/architecture.md) · [Multi-agent](docs/multi-agent-architecture.md) · [RAG](docs/rag-pipeline.md) · [Business workflows](docs/business-workflows.md) · [Voice](docs/voice.md) · [MCP](docs/mcp.md) ·
[Security testing](docs/security-testing.md) · [Evaluation](docs/evaluation.md).

## License

The original project code is released under the [MIT License](LICENSE). Third-party software, models and data keep their own licences: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
