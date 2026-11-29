# Architecture

An overview with diagrams. Every box names the code that implements it; the detailed design
documents are linked from each section. Diagrams are Mermaid (rendered by GitHub and most
Markdown viewers). Checked against the code on 2026-11-28 (Phase 7).

Contents: [1 Containers and trust boundaries](#1-containers-and-trust-boundaries) ·
[2 One customer turn](#2-one-customer-turn) · [3 Agent graph](#3-agent-graph) ·
[4 Action state machine](#4-action-state-machine) ·
[5 Tenant isolation](#5-tenant-isolation-and-database-roles) ·
[6 Knowledge ingestion](#6-knowledge-ingestion) · [7 Live updates](#7-live-updates) ·
[8 Read-only configuration views](#8-read-only-configuration-views-phase-7) ·
[9 Where to read more](#9-where-to-read-more)

## 1. Containers and trust boundaries

```mermaid
flowchart LR
  subgraph Browser["Browser (untrusted)"]
    Store["Store page<br/>web/app/store"]
    Widget["Widget iframe<br/>web/app/widget + public/embed.js"]
    Dash["Staff dashboard<br/>web/app/(dashboard)"]
  end
  subgraph Local["Docker Compose (docker-compose.yml)"]
    Web["web: Next.js :3000"]
    API["api: FastAPI :8000<br/>backend/app/main.py"]
    Worker["worker<br/>backend/app/worker.py"]
    Sandbox["sandbox: SANDBOX commerce<br/>backend/sandbox/main.py"]
    Crawl["egress-proxy, crawler, crawl-runner<br/>website ingestion, §8b"]
    Speech["speech: local STT/TTS<br/>backend/speech/, §8c"]
    DB[("db: Postgres 16 + pgvector<br/>RLS on every tenant table")]
  end
  LLM["LLM provider<br/>Groq, or the local mock<br/>agents/llm/"]

  Store -- "postMessage: open/closed only" --> Widget
  Widget -- "customer token (Bearer)" --> API
  Dash -- "staff token + X-Tenant-Id" --> API
  Web -. "server-side widget config" .-> API
  API -- "escalyn_app role" --> DB
  Worker -- "escalyn_worker role" --> DB
  Sandbox -- "escalyn_sandbox role, sandbox schema" --> DB
  API -- "short-lived signed JWT per call<br/>integrations/commerce.py" --> Sandbox
  API -- "public passages + customer text only" --> LLM
```

Trust boundaries:
- **Browser → API.** Every request carries a token; the API resolves the tenant itself from a
  membership row (`auth/deps.py: get_principal`). `X-Tenant-Id` only *selects*.
- **Store page ↔ widget.** Different origins. The widget's CSP `frame-ancestors` allowlist
  (`web/lib/csp.ts`) decides who may embed it; `embed.js` accepts only "open/closed" and
  "left/right" from the frame. Today the widget is served from the dashboard's origin; a separate
  origin is required before public hosting (`docs/deployment.md`).
- **API → commerce.** Tokens are minted per call, scoped to a tenant and, for customer data, a
  customer (`HttpCommerceAdapter._token`). The commerce service enforces ownership itself.
- **API → model.** Internal documents, notes and order data never go to a model
  (`docs/multi-agent-architecture.md` §8). Verified order data is inserted by code after the
  model has chosen an operation.

## 2. One customer turn

```mermaid
sequenceDiagram
  participant W as Widget
  participant A as API (agents/runtime.py)
  participant D as Postgres
  participant G as Agent graph (agents/graph.py)
  participant C as Commerce (sandbox)
  W->>A: POST /public/conversations/{id}/messages {content, client_id}
  A->>D: short tx: lock conversation, store message (client_id unique),<br/>version+1, create agent run with a lease, COMMIT
  A->>G: run the graph (checkpoint after every step)
  G->>C: read tools (verified customer only)
  G-->>A: reply + proposed actions
  A->>D: publish: ownership + version + lease check, then commit reply and events
  A-->>W: 201 with the reply
  D-->>W: SSE: committed events (stream.py)
```

- A second message while a turn runs gets `409 turn_in_progress`; the widget retries only that
  conflict, with the same `client_id` (`web/lib/turn.ts`).
- If a person took over during the turn, `publish` sees a new ownership version and the AI reply
  is not published.

## 3. Agent graph

```mermaid
flowchart TD
  S([START]) --> GI[guard_input<br/>rules.py]
  GI -->|mandatory escalation rule| ES[escalation]
  GI -->|AGENT_MODE=multi| SUP[supervisor<br/>supervisor.py]
  GI -->|AGENT_MODE=single| SA[single_agent<br/>single.py]
  SUP -->|Send| K[knowledge<br/>specialists.py]
  SUP -->|Send| T[transaction<br/>specialists.py]
  SUP --> SY[synthesize]
  SUP --> ES
  K --> RV[review]
  T --> RV
  RV -->|more work| SUP
  RV -->|escalate| ES
  SA --> SY
  SA -->|escalate| ES
  SY --> OG[output_guard]
  SY -->|escalate| ES
  ES --> OG
  OG --> PB[publish<br/>publish.py]
  PB --> E([END])
```

Two `Send`s in one step run concurrently; `review` waits for both. Knowledge claims pass an
exact-quote grounding check, a completeness check and a separate verifier model before use
(`specialists.py: assess_and_verify`). Budgets (hops, tool calls, model calls, tokens, deadline)
are in `budget.py`. Details: `docs/multi-agent-architecture.md`.

## 4. Action state machine

Enforced by a database trigger (`alembic/versions/0004_actions.py`), so no code path, including
a buggy one, can skip a step. The executor (`modules/actions/executor.py`) is the only code that
sends a mutation.

```mermaid
stateDiagram-v2
  [*] --> proposed
  proposed --> awaiting_confirmation
  proposed --> awaiting_approval
  proposed --> authorized
  proposed --> rejected
  awaiting_confirmation --> awaiting_approval: customer confirms,<br/>above the approval threshold
  awaiting_confirmation --> authorized: customer confirms
  awaiting_confirmation --> rejected
  awaiting_approval --> authorized: manager approves
  awaiting_approval --> rejected
  authorized --> executing: claimed with a lease
  authorized --> rejected
  authorized --> failed
  executing --> succeeded: verified by re-reading the resource
  executing --> failed
  executing --> unknown_outcome: timeout / ambiguous 5xx
  unknown_outcome --> succeeded: reconciled by idempotency key
  unknown_outcome --> failed
  unknown_outcome --> authorized: staff-authorized retry only
  succeeded --> [*]
  failed --> [*]
  rejected --> [*]
```

Policy limits (approval threshold, platform maximum, damage window, expiries, rate limits) are
evaluated by code (`modules/actions/policy.py`) and are visible read-only on the Agent settings
page. Details: `docs/business-workflows.md`.

## 5. Tenant isolation and database roles

```mermaid
flowchart LR
  subgraph Roles["Postgres roles (bootstrap_db.py)"]
    O["escalyn (owner)<br/>migrations, harness only"]
    APP["escalyn_app<br/>API"]
    WK["escalyn_worker<br/>ingestion"]
    SB["escalyn_sandbox<br/>commerce service"]
  end
  APP -->|"SET app.tenant_id, app.audience (transaction-local)"| RLS{{"RLS policies<br/>tenant_isolation + audience"}}
  RLS --> T[(tenant tables)]
  WK --> RLS
  SB --> SS[(sandbox schema only)]
```

- The API never connects as the owner (`db.py: assert_safe_db_role`).
- `set_context` uses transaction-local settings, so a pooled connection cannot carry one
  tenant's context into the next request.
- Composite foreign keys `(tenant_id, id)` stop cross-tenant references even for buggy code.
- `audience` keeps internal knowledge from public (customer) requests.

## 6. Knowledge ingestion

```mermaid
flowchart LR
  U[Upload<br/>api/v1/knowledge.py] --> V[(document_versions<br/>status queued)]
  V --> J[(jobs)]
  J -->|claim_job: FOR UPDATE SKIP LOCKED| W[worker.py]
  W --> P[parse in a child process] --> C[chunk] --> E[embed<br/>FastEmbed bge-small] --> PUB[publish atomically<br/>status ready]
  PUB --> CH[(chunks: vector + tsvector<br/>embedding_model recorded)]
  Q[Search] --> H[hybrid: vector + keyword, RRF<br/>knowledge/retrieval.py] --> G{evidence gate<br/>similarity + coverage}
```

Details: `docs/rag-pipeline.md`. The Integrations page compares the model recorded on the chunks
with the configured one.

## 7. Live updates

Commands are ordinary HTTP POSTs. Updates flow one way over SSE: routes in `api/v1/stream.py`,
logic in `modules/events/stream.py`, reading the committed `conversation_events` outbox, so a
client that reconnects with its cursor misses nothing and never sees uncommitted data. Each poll
is a short transaction that re-authorizes first, so a revoked session or removed staff member
loses the stream within one interval. Events carry identifiers only; the client refetches
through the normal authorized routes, which makes a duplicate or replayed event harmless. The
browser reads SSE with `fetch()` so the token stays in a header (`web/lib/sse.ts`). Details:
`docs/customer-operator-experience.md` §3–4.

## 8. Read-only configuration views (Phase 7)

```mermaid
flowchart LR
  P["/integrations, /agent-settings<br/>admin + manager only"] --> API2["api/v1/system.py"]
  API2 --> CFG["Settings (environment)<br/>explicit allow-list, no secrets"]
  API2 --> HC["commerce /healthz<br/>live, no credentials sent"]
  API2 --> REC[("this tenant's actions,<br/>trace_events, chunks (RLS)")]
```

No write route exists. The model provider is never called from these pages (it would spend
quota); its health is shown from recorded calls. `make preflight` (`app/preflight.py`) checks
whether a configuration would be safe to expose publicly.

## 8a. MCP server (Phase 8A)

A local stdio adapter (`backend/mcp_server/`) over the HTTP API, holding only a scoped MCP
credential. The backend is the boundary: `get_identity` accepts an MCP credential only on the
endpoints in `app/auth/mcp.py: MCP_ROUTES` (method + endpoint function → scope), pins the tenant to
the credential, and the existing role checks use the user's current role. Diagram and tool list:
`docs/mcp.md`.

## 8b. Website ingestion (Phase 8B)

```mermaid
flowchart LR
  subgraph Internet["Internet (untrusted pages)"]
    Site["a public website"]
  end
  subgraph Compose["Docker Compose"]
    API["api<br/>api/v1/crawl.py<br/>creates crawl_jobs only"]
    DB[("db<br/>crawl_jobs, crawl_job_pages,<br/>web_pages, documents (RLS)")]
    Runner["crawl-runner<br/>modules/crawl/runner.py<br/>escalyn_crawl role, NO internet"]
    Crawler["crawler<br/>crawler/service.py + fetch.py<br/>no credentials, no DB, no internet"]
    Proxy["egress-proxy<br/>crawler/proxy.py<br/>resolve once, public addresses only, pin"]
    Worker["worker<br/>existing parse/chunk/embed"]
  end
  API -- "escalyn_app" --> DB
  Runner -- "escalyn_crawl, crawl_data (internal)" --> DB
  Runner -- "POST /fetch<br/>crawl_rpc (internal)" --> Crawler
  Crawler -- "CONNECT / absolute GET<br/>crawl_egress (internal)" --> Proxy
  Proxy -- "egress (the only route out)" --> Site
  Worker -- "escalyn_worker" --> DB
```

Networks (`docker-compose.yml`): `crawl_rpc`, `crawl_egress` and `crawl_data` are
`internal: true` (Docker gives them no route out). The crawler is on `crawl_rpc` + `crawl_egress`
only, so it can reach nothing but the proxy, and it has no credential to use anywhere. The runner
is on `crawl_data` + `crawl_rpc`: database and crawler, no internet (it parses the untrusted HTML,
in a child process with an empty environment and resource limits). It uses its own role
`escalyn_crawl` (migration 0009): crawl tables, inserting **internal web** documents only, their
versions and ingest jobs, audit rows; its password is a Docker secret file
(`.secrets/crawl_db_password`). Only `egress-proxy` is on a network with a route out, and it is on
no network shared with `db`, `api` or `sandbox`. `make crawler-isolation` proves this from inside
each container with real sockets.

Defence in layers, each tested on its own (`tests/test_crawler_net.py`):
1. **URL rules** (`crawler/urls.py`): http/https only, ports 80/443, no credentials, no IP literals
   in any spelling (decimal, octal, hex, short, IPv6, mapped), no single-label or reserved names
   (`localhost`, `.internal`, `.local`, …), length and character limits, canonical form.
2. **The proxy** (`crawler/proxy.py`): resolves the name **once**, refuses if **any** answer is not
   globally routable unicast (IPv4 and IPv6, incl. IPv4 hidden in IPv6, metadata, CGNAT,
   documentation and benchmark ranges), then connects to **that exact address** (DNS rebinding
   cannot swap it). CONNECT only to 443; plain GET/HEAD only to 80; strict request parsing (no
   bodies or framing headers, no bare CR/LF, Host must match the target); for plain HTTP exactly
   one rewritten request with allow-listed headers; at most 32 connections.
   **What the proxy cannot see:** for HTTPS it only sees `CONNECT host:443`. TLS runs end to end
   between the crawler and the site, so the HTTP method, path, headers and body inside the tunnel
   are encrypted and the proxy neither inspects nor enforces them. For HTTPS it guarantees the
   destination (a public, pinned address on port 443) and byte/time limits only.
3. **The fetcher** (`crawler/fetch.py`) is what makes HTTPS requests GET-only: it has exactly
   one outbound call, `client.stream("GET", …)`; the RPC accepts no method, body or headers
   (tests pin all three, including inside a real TLS tunnel). It always through the proxy (`trust_env=False`), TLS verified
   end-to-end against the host name (the proxy only tunnels), redirects followed by hand: each hop
   re-canonicalised, kept on the starting host, never from HTTPS down to HTTP, paced (1 s), max 5;
   robots.txt follows the same rules.
   **Residual risk:** if the crawler process itself were compromised, it could send any method or
   body inside a TLS tunnel (e.g. submit a form) to any *public* host on port 443. It still could
   not reach internal services, the database, the host or metadata endpoints, holds no credential
   to misuse, and is limited to 32 connections, 12 MB and 60 s per tunnel. Closing this would need
   TLS interception or per-job destination binding in the proxy; not done.
   Content types text/html, xhtml, text/plain; 2 MB after decompression (streamed, so a gzip bomb
   stops at the limit); 20 s timeouts.
4. **The runner**: robots.txt per RFC 9309 (`crawler/robots.py`: wildcards, `$`, longest match,
   user-agent groups; fail closed if it cannot be read; 4xx = no rules except 401, 403 and 429,
   which deny everything), same-host
   links only, `max_pages` (≤ 100, default cap 50) and `max_depth` (≤ 3, default cap 2), 1 s
   between every request to the site including robots.txt (robots Crawl-delay wins, up to 10 s), meta robots noindex/nofollow, per-org
   limits (2 active jobs, 20 per day, 500 documents).
5. **Content**: `modules/crawl/extract.py` keeps visible prose and headings, drops scripts, styles,
   forms, navigation chrome and hidden elements, and flags text that addresses an AI assistant.
   Pages are **always created internal**. Only `POST /knowledge/web-pages/{id}/publish` (admin)
   makes one public, and only if the request carries the hash of the text the admin reviewed and
   that exact text is the searchable version; flagged pages need an explicit acknowledgement; the
   generic document PATCH (either direction) and version upload refuse web documents. A changed page that is already published becomes
   `update_pending`: customers keep the reviewed text until an admin publishes the update.

Jobs: `claim_crawl_job` (like `claim_job`) leases one job; every page is one transaction (page
record, document/version, outcome, counters), so a crash loses at most the page in flight, and
the next runner resumes from the frontier after the lease expires (3 attempts). Unchanged pages
are detected by conditional GET (ETag/Last-Modified) or by content hash; identical text under
another URL is recorded as a duplicate and not ingested. Cancellation takes effect between
pages. Crawled documents then go through the existing worker, retrieval, citations and RLS.

## 8c. Voice (Phase 8C)

Push-to-talk input and read-aloud replies in the customer widget, with **local** models
(sherpa-onnx: Whisper `base.en` int8, Silero VAD, Piper LJSpeech voice) in a separate `speech`
container. Voice is an input/output layer only: `POST /public/conversations/{id}/voice/transcribe`
returns text and creates nothing; the widget puts it in the message box and the customer sends it
with the normal message route. `POST …/messages/{id}/speech` speaks one existing message, only if
the API's own rule allows it (assistant or support-agent reply, not account data, no codes,
emails, card numbers or credential words). No endpoint speaks arbitrary text.

```mermaid
flowchart LR
  W["widget (customer token)"] -- "WAV ≤ 30 s / message id" --> API["api<br/>api/v1/voice.py<br/>auth, ownership, WAV check, limits"]
  API -- "speech_rpc (internal)" --> S["speech<br/>no DB, no secrets, no internet,<br/>read-only, non-root, 1 inference at a time"]
  API -- "normal message route<br/>(only when the customer presses Send)" --> P["agents, guards,<br/>confirmation, approval"]
```

The browser records 16 kHz mono 16-bit WAV, so the server only parses a strict WAV header
(`speech/wav.py`, used by both the API and the speech service): no codecs, no FFmpeg, no
decompression. Audio is never written to disk or logged. Details: `docs/voice.md`.

## 9. Where to read more

| Topic | Document |
|---|---|
| Agents, grounding, budgets, concurrency | `docs/multi-agent-architecture.md` |
| Retrieval and ingestion | `docs/rag-pipeline.md` |
| Actions, policy engine, workflows A–E | `docs/business-workflows.md` |
| Widget, live updates, handoff, copilot | `docs/customer-operator-experience.md` |
| Evaluation harness and results | `docs/evaluation.md` |
| Security suite and known gaps | `docs/security-testing.md` |
| Analytics definitions | `docs/analytics.md` |
| Deployment blockers and plan | `docs/deployment.md` |
| Learning and interview guide | `docs/learning-guide.md` |
| Requirement-by-requirement status | `docs/definition-of-done.md` |
| MCP server, credentials, tools | `docs/mcp.md` |
| Website ingestion: limits | `docs/security-testing.md`, `docs/architecture.md` §8b |
| Voice: models, privacy, setup | `docs/voice.md` |
