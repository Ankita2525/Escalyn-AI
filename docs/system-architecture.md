# Escalyn AI: system architecture

A consolidated overview of the system **as implemented** (local Docker Compose, migration head 0009). Nothing here describes a future or hosted system. Each section names the code and links the detailed, phase-dated design documents.
Diagrams are Mermaid. Source of truth for any detail is the code; the per-component documents were written and checked phase by phase.

1 [Context](#1-context) · 2 [Containers and trust boundaries](#2-containers-and-trust-boundaries) · 3 [One customer turn](#3-one-customer-turn) · 4 [Agent routing, single vs multi](#4-agent-routing-single-versus-multi-agent) · 5 [Retrieval and verification](#5-knowledge-retrieval-and-verification) · 6 [Identity and authorization](#6-customer-verification-and-authorization) · 7 [Action state machine](#7-transaction-state-machine) · 8 [Failure handling](#8-failure-handling-idempotency-and-recovery) · 9 [Real time](#9-real-time-communication) · 10 [MCP and crawler](#10-mcp-and-crawler-isolation) · 11 [Observability](#11-observability) · 12 [Voice](#12-local-speech) · 13 [Tenant isolation](#13-tenant-isolation) · 14 [Trade-offs](#14-engineering-trade-offs-and-known-limitations)

## 1. Context

Escalyn is a B2B platform. A business (tenant) embeds a widget in its website; end customers chat with an AI assistant; the business's staff use a dashboard. The demonstration business, **Acme Store**, is fictional and its commerce service is a **sandbox**: orders, refunds and emails are simulated.

```mermaid
flowchart LR
  C["End customer"] -->|chat, optional voice| W["Embedded widget"]
  W --> P["Escalyn platform"]
  S["Business staff<br/>admin, manager, specialist"] -->|dashboard| P
  P -->|public passages + customer text| M["Model provider<br/>Groq or labelled mock"]
  P -->|scoped, per-call tokens| B["Business systems<br/>(sandbox commerce)"]
  D["Developer tools"] -->|MCP, scoped credential| P
```

## 2. Containers and trust boundaries

```mermaid
flowchart LR
  subgraph Browser["Browser (untrusted)"]
    Store["Business page"] --- Widget["Widget iframe"]
    Dash["Staff dashboard"]
  end
  subgraph Local["docker-compose.yml"]
    Web["web: Next.js :3000"]
    API["api: FastAPI :8000"]
    Worker["worker: parse, chunk, embed"]
    Sandbox["sandbox: simulated commerce"]
    Speech["speech: local STT/TTS<br/>no DB, no secrets, no internet"]
    Crawl["egress-proxy, crawler, crawl-runner"]
    DB[("db: Postgres 16 + pgvector")]
  end
  LLM["Model provider"]
  Store -->|"postMessage: open/closed, voice flag; parent commands: prepare only"| Widget
  Widget -->|customer token| API
  Dash -->|staff token + X-Tenant-Id| API
  API -->|escalyn_app role| DB
  Worker -->|escalyn_worker role| DB
  Sandbox -->|escalyn_sandbox role| DB
  API -->|short-lived signed JWT per call| Sandbox
  API --> Speech
  API -->|public passages + customer text only| LLM
```

- **Browser to API:** every request carries a token. The API resolves the tenant itself from a membership row (staff) or a signed customer session; `X-Tenant-Id` only selects among the caller's memberships.
- **Store page and widget:** different origins. The widget's CSP `frame-ancestors` allowlist (`web/lib/csp.ts`, `web/proxy.ts`) decides who may embed it. The page can pass only an allowlisted "prepare this starting point" command, which the widget re-validates by origin; it cannot send, verify, record or act.
- **API to commerce:** tokens are minted per call, scoped to a tenant and, for customer data, a customer. The commerce service enforces ownership itself.
- **API to model:** internal documents, staff notes and order data never go to a model; verified order data is inserted by code after the model has chosen an operation.

## 3. One customer turn

```mermaid
sequenceDiagram
  participant W as Widget
  participant A as API (agents/runtime.py)
  participant D as Postgres
  participant G as Agent graph (agents/graph.py)
  participant C as Commerce (sandbox)
  W->>A: POST message {content, client_id}
  A->>D: short tx: lock conversation, store message (client_id unique), version+1, create run with lease
  A->>G: run graph (checkpoint after every step)
  G->>C: read tools (verified customer only)
  G-->>A: reply + proposed actions
  A->>D: publish: ownership + version + lease check, then commit reply and events
  A-->>W: 201 with the reply
  D-->>W: SSE: committed events
```

A second message while a turn runs gets `409 turn_in_progress` (the widget retries only that, with the same `client_id`). If a person took over during the turn, `publish` sees a new ownership version and the AI reply is **not** published.

## 4. Agent routing: single versus multi-agent

`AGENT_MODE` selects the design. Both share the input guard, retrieval, deterministic grounding checks, tools, escalation rules, output guard and publish protection.

```mermaid
flowchart TD
  S([START]) --> GI[guard_input]
  GI -->|mandatory escalation| ES[escalation]
  GI -->|multi| SUP[supervisor]
  GI -->|single| SA[single_agent]
  SUP -->|Send, may run in parallel| K[knowledge]
  SUP -->|Send| T[transaction]
  SUP -->|nothing to dispatch| SY[synthesize]
  SUP --> ES
  K --> RV[review]
  T --> RV
  RV -->|more work| SUP
  RV -->|escalate| ES
  SA --> SY
  SY --> OG[output_guard]
  ES --> OG
  OG --> PB[publish]
```

- **Supervisor** chooses a route (answer, ask, knowledge, transaction, both in parallel, hand off) and never answers or acts itself; its routing decision is recorded each turn. Two `Send`s in one step run concurrently and `review` waits for both.
- **Knowledge specialist** retrieves, judges passages, quotes one sentence per claim; a separate **verifier** call checks each quote entails the claim.
- **Transaction specialist** looks up orders for a verified customer and can only *propose* actions; the **policy engine** (ordinary code) decides.
- **Single-agent baseline** does retrieval plus one combined call and has no separate verifier.
- Budgets (hops, tool calls, model calls, tokens, deadline) and loop guards live in `agents/budget.py`. Detail: [multi-agent-architecture.md](multi-agent-architecture.md).

## 5. Knowledge retrieval and verification

```mermaid
flowchart LR
  U[Upload or published web page] --> Q[(jobs queue)] --> W[worker: parse in a child process, chunk, embed bge-small] --> CH[(chunks: vector + tsvector)]
  Q2[Question] --> H["hybrid retrieval<br/>vector + keyword, rank fusion"] --> G{"evidence gate<br/>similarity and coverage"}
  G -->|insufficient| AB[abstain: say it cannot find an answer]
  G --> A[judge passages] --> QT[exact-quote grounding] --> V["verifier: does the quote entail the claim?"] --> R[reply with citations]
```

Customers see **public** documents only; internal documents are hidden by row-level security and audience. A missing verifier verdict counts as unsupported. Detail: [rag-pipeline.md](rag-pipeline.md).

## 6. Customer verification and authorization

```mermaid
sequenceDiagram
  participant C as Customer
  participant A as API
  participant S as Store (sandbox)
  C->>A: asks an account question (anonymous session)
  A-->>C: "Please verify your identity first" (code-generated reply)
  C->>A: email
  A->>S: look up customer (same reply whether or not the email exists)
  S-->>A: one-time code to the sandbox inbox (stand-in for email)
  C->>A: 6-digit code (HMAC stored, 10 minutes, 5 guesses)
  A-->>C: session row marked verified for 4 hours (cannot switch customer)
  Note over C,A: Widget offers "Continue" only for the question held before the prompt, re-checks the same verified email, sends once
  C->>A: order question
  A->>S: scoped short-lived token for that customer
  S-->>A: order only if owned (same answer for someone else's or a missing order)
```

Ownership is checked **twice**: by the policy engine and again by the store. The browser and the model never hold the store token. Detail: [business-workflows.md §3](business-workflows.md).

## 7. Transaction state machine

Enforced by a database trigger (`alembic/versions/0004_actions.py`), so no code path can skip a step. The executor is the only code that sends a mutation.

```mermaid
stateDiagram-v2
  [*] --> proposed
  proposed --> awaiting_confirmation
  awaiting_confirmation --> awaiting_approval: customer confirms, above threshold
  awaiting_confirmation --> authorized: customer confirms
  awaiting_approval --> authorized: manager approves
  awaiting_confirmation --> rejected
  awaiting_approval --> rejected
  authorized --> executing: claimed with a lease
  executing --> succeeded: verified by re-reading the resource
  executing --> failed
  executing --> unknown_outcome: timeout or ambiguous 5xx
  unknown_outcome --> succeeded: reconciled by idempotency key
  unknown_outcome --> failed
  unknown_outcome --> authorized: staff-authorized retry only
  succeeded --> [*]
  failed --> [*]
  rejected --> [*]
```

Confirmation and approval are bound to a hash of the exact parameters. The approval threshold ($100 by default), platform maximum, damage window and expiries are enforced in code (`modules/actions/policy.py`) and shown read-only on the Agent settings page.

## 8. Failure handling, idempotency and recovery

| Event | Result |
|---|---|
| Request never sent | `failed` on first send; `unknown_outcome` on a retry |
| Definite "no" from the store | `failed` |
| 500, 503, timeout, lost response | `unknown_outcome`, then one automatic read-only reconcile |
| Success reply but the re-read disagrees | `unknown_outcome` |
| Success reply and the re-read matches | `succeeded`, `verified: true` |

- **Idempotency:** action id and key are derived from the turn, type and resource and reused for every send; the store keeps key, request fingerprint and response in the same transaction as the change; same key with a different request is rejected.
- **No transaction is held open** while calling the store or a model: short claim, HTTP call, short record.
- **Reconcile only reads.** "Not found yet" is not proof of failure, so nothing retries a mutation automatically; retry is a manager button that reconciles first, with the same key, at most 3 sends.
- A success message is written by code from a verified `succeeded` action; the output guard strips completion claims from model text.
- Turns checkpoint after every step; an interrupted turn can be resumed from its trace. Detail: [business-workflows.md §8-9](business-workflows.md).

## 9. Real-time communication

Commands are ordinary HTTP POSTs; updates flow one way over **Server-Sent Events** (`api/v1/stream.py`, `modules/events/stream.py`) from a committed `conversation_events` outbox, so a reconnecting client with its cursor misses nothing and never sees uncommitted data.
Each poll re-authorizes, so a revoked session loses the stream within one interval. Events carry identifiers only; the client refetches through the normal authorized routes, making duplicates harmless. The browser reads SSE with `fetch()` so tokens stay in headers (`web/lib/sse.ts`).
Used by the widget, the inbox, notifications, the approvals count and live action status. Pages without a subscription are not real-time. While a person owns a conversation the AI is suppressed; the customer widget shows "waiting" until a person has actually written.

## 10. MCP and crawler isolation

**MCP** (`backend/mcp_server`): a local stdio server with a revocable, scoped credential. The trust boundary is the **backend**: an allow-list maps method and endpoint to scope, deny by default; credentials are stored as hashes; the server cannot approve, confirm, refund, cancel or message customers. [mcp.md](mcp.md).

**Crawler** (website ingestion):

```mermaid
flowchart LR
  API["api: creates crawl jobs only"] --> DB[("db")]
  Runner["crawl-runner<br/>own DB role, no internet"] --> DB
  Runner -->|internal network| Crawler["crawler<br/>no credentials, no DB"]
  Crawler -->|internal network| Proxy["egress-proxy<br/>resolve once, public addresses only, pin"]
  Proxy --> Site["public website"]
```

Only the proxy has a route out. Pages stay **internal** until an admin publishes exactly the text they reviewed (bound by hash); page text is reference only and cannot change policy. `make crawler-isolation` proves the network boundary from inside the containers. [architecture.md §8b](architecture.md).

## 11. Observability

Every turn writes `trace_events` (kind, agent, name, status, start, duration, tokens, small attribute set). Prompts, document text and model reasoning are not stored. The **Agent Intelligence Map** (`/traces`) derives each stage's state **only** from those rows: executed, verified (a deterministic check that passed), rejected or flagged, failed, or "did not run" (no events; the reason is not guessed). Retries are counted, unknown tokens stay unknown, an edge is drawn only where both ends have events, and replay merely highlights recorded history without calling a model or tool.
The **AI Performance Lab** (`/analytics`) shows operational analytics from sandbox records and, separately, published evaluation runs; incomplete runs are labelled and kept. [evidence](engineering-evidence.md).

## 12. Local speech

```mermaid
flowchart LR
  W["widget (customer token)"] -->|"WAV up to 30 s / message id"| API["api: auth, ownership, strict WAV check, limits"]
  API -->|internal RPC| S["speech container<br/>sherpa-onnx: Whisper base.en int8, Silero VAD, Piper<br/>no DB, no secrets, no internet, one inference at a time"]
  API -->|only when the customer presses Send| P["normal message route:<br/>guards, confirmation, approval"]
```

Voice is an input and output layer only: transcription returns text and creates nothing; read-aloud speaks one existing message and only if the API allows it (no account data, codes, emails or card numbers); no endpoint speaks arbitrary text. Off by default per tenant; audio is never stored or logged; a spoken "yes" never confirms an action. [voice.md](voice.md).

## 13. Tenant isolation

```mermaid
flowchart LR
  subgraph Roles["Postgres roles"]
    O["owner: migrations only"]
    APP["escalyn_app: API"]
    WK["escalyn_worker"]
    SB["escalyn_sandbox"]
  end
  APP -->|"SET app.tenant_id, app.audience (transaction-local)"| RLS{{"RLS policies"}}
  RLS --> T[(tenant tables)]
  WK --> RLS
  SB --> SS[(sandbox schema only)]
```

The API refuses to start as a superuser, BYPASSRLS or owner role; context settings are transaction-local so pooled connections cannot leak; composite `(tenant_id, id)` foreign keys prevent cross-tenant references; `messages` and `audit_log` are append-only for the API role. `users` is a global table because a person can belong to several tenants.

## 14. Engineering trade-offs and known limitations

| Choice | Gain | Cost |
|---|---|---|
| Supervisor graph, not free-form agent chat | bounded, testable, traceable | less flexible |
| Code assembles replies | no new facts at synthesis | stiffer wording |
| Separate verifier call | catches unsupported claims | extra latency and tokens (see the measured benchmark) |
| Deterministic checks | cheap, predictable | English-only, can reject good paraphrases |
| Own provider protocol | exact control of errors and fields | each adapter is maintained here |
| Postgres for checkpoints, queue and locks | no extra infrastructure | one connection per turn |
| Synchronous JSON reply | simple, testable | no token streaming |
| SSE outbox for live updates | resumable, authorized, simple | one-way; commands are separate HTTP calls |

Known limits that matter for hosting: development sign-in has no password; no per-IP limits on development login, uploads and search; widget served from the dashboard origin; tokens in browser storage; no malware scanning of uploads, OCR or JavaScript rendering; agent checkpoints hold message text and public passages and are deleted with their conversation or tenant and purged by the worker on a retention setting (default 24 h for finished work).
Full list and what to change: [production-readiness.md](production-readiness.md), [deployment.md](deployment.md).
