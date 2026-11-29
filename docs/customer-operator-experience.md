# Customer and operator experience (Phase 5)

Everything here runs against the **SANDBOX** commerce service. No real order, payment or email
exists. Keep the system on your own machine: it uses development sign-in with no password.

Contents: [pieces](#1-the-pieces) · [widget](#2-widget) · [real time](#3-real-time-updates) ·
[event recovery](#4-event-recovery-and-duplicates) · [handoff](#5-human-handoff) ·
[copilot](#6-operator-copilot) · [inbox, approvals, notifications](#7-inbox-approvals-notifications) ·
[security](#8-security-and-trade-offs) · [demo](#9-manual-demo) ·
[Mac upgrade](#10-mac-upgrade-from-phase-4) · [verification](#11-what-was-verified) ·
[limitations](#12-known-limitations) · [interview Q&A](#13-interview-questions)

## 1. The pieces

```
 Customer's website (http://127.0.0.1:3000/store in the demo)
   └─ embed.js ─ creates ─► <iframe src="http://localhost:3000/widget/wk_demo_acme">
                              │ customer token (Authorization header only)
 Staff dashboard ─────────────┤ staff token + X-Tenant-Id
 (inbox, approvals)           ▼
                         FastAPI: HTTP POST for commands, SSE for "something changed"
                              │
                         PostgreSQL: data + conversation_events (written by triggers)
```

Phase 5 added **no new agent and no new service**. The four agents, retrieval, policy engine,
approval workflow, checkpoints, idempotency and recovery are unchanged. The only change inside
the agent code is that the Knowledge Agent's "assess and verify" step became a function the
copilot can reuse.

## 2. Widget

**Beginner.** A shop owner pastes one line into their website. A round button appears. It opens
a chat where the visitor can ask questions, prove who they are, confirm requests and reach a
person.

```html
<script src="http://localhost:3000/embed.js" data-widget-key="wk_demo_acme" async></script>
```

**Intermediate.** `embed.js` creates an iframe that loads from the Escalyn origin. Browsers
stop a page from reading a cross-origin iframe, so the shop's scripts cannot read the chat, the
session token or the one-time code the customer types. The widget cannot read the shop's page
either. The launcher button is drawn inside the iframe; the frame only tells the parent "I am
open or closed, left or right" with `postMessage`.

**Advanced.**
- *Message validation.* The widget posts only to the parent origin if the tenant allowlisted it
  (never `*`). `embed.js` accepts a message only if `event.origin` is the widget origin **and**
  `event.source` is its own iframe. The only fields read are a boolean and `left`/`right`.
- *Framing policy.* `web/proxy.ts` reads the tenant's allowed origins and sends
  `Content-Security-Policy: frame-ancestors …` for `/widget/<key>`. If the settings cannot be
  read, it sends `'none'` (fail closed). Every other page sends `frame-ancestors 'none'` and
  `X-Frame-Options: DENY`, so the dashboard cannot be click-jacked. Scripts need a per-request
  nonce.
- *Session.* A session is created only when the visitor first does something. The token and
  conversation id are kept in `localStorage`, keyed by widget key, so a reload keeps the chat.
  In a third-party frame, browsers partition or may block that storage; if blocked, the chat
  lasts until reload. **End chat** revokes the session on the server.
- *Sending.* Each message has a random `client_id`. If the network fails, **Retry** resends the
  same id; the server stores and answers it once.
- *Honest states.* "Completed and verified" appears only when the action record says the
  sandbox re-read matched. AI messages say "AI assistant"; people say "Support agent (a
  person)". Operator names are not sent to customers.
- *Accessibility.* The input is focused on open, Escape closes and returns focus to the
  launcher, controls have labels, new messages are announced (`aria-live`), brand-colour text
  switches between black and white for contrast, and the chat fills screens narrower than 480
  px. This was not audited with a screen reader.

**What the widget cannot do, by construction:** it has no staff code, no staff routes, no
sandbox inbox, no fault controls and no secrets. `web/tests/boundary.test.tsx` walks the
widget's import graph and fails if it reaches staff modules.

## 3. Real-time updates

**Beginner.** Without reloading, the customer sees the operator's reply and the operator sees
the customer's message.

| Option | How | Why / why not here |
|---|---|---|
| Polling | Ask "anything new?" every few seconds | Simplest. Slow or wasteful, and you still need a cursor to avoid missing things |
| **SSE (chosen)** | One long HTTP response; server pushes lines | One direction is all we need. Plain HTTP: same auth, same proxies, built-in idea of event ids |
| WebSocket | Two-way persistent socket | Useful for typing indicators or voice. Needs its own auth, heartbeat, reconnect and scaling story |

Commands (send, confirm, approve, take over) stay ordinary **HTTP POST**, so each has normal
authorization, validation, status codes and idempotency.

**Intermediate.** The browser's `EventSource` cannot send an `Authorization` header, which
tempts people to put tokens in the URL, where logs keep them. Escalyn reads SSE with `fetch()`
(`web/lib/sse.ts`), so the token stays in a header. The only URL parameter is the cursor.

Events carry **no content**: only `seq`, `type`, `conversation_id` and a record id. On each
event the client refetches through the normal authorized API. So the stream cannot leak message
text, a replayed event is harmless, and there is one authorization path for data.

| Stream | Who | Sees |
|---|---|---|
| `GET /api/v1/public/conversations/{id}/events` | that conversation's customer | `message.created`, `conversation.updated`, `action.updated`, `turn.started`, `turn.finished` |
| `GET /api/v1/events` | staff of one tenant | the above for the tenant, plus notes, handoffs, notifications, staff-only changes |

**No unvalidated model text is ever streamed.** There is no token streaming. The widget shows a
progress line while the turn runs, and the answer appears only after grounding checks, the
verifier, the output guard and the ownership/version check have passed and the transaction
committed. The trade-off is a slower-feeling first word.

**Advanced: how the server side works** (`app/modules/events/stream.py`).
- Database **triggers** write `conversation_events` rows inside the same transaction as the
  change. No application code path can forget to publish, and a rollback removes the event.
- Each open stream polls every 0.7 s in a **short transaction**. No `LISTEN/NOTIFY`, Redis or
  broker. Cost grows with the number of open streams; that is fine for a demo and is the first
  thing to change at scale (add `NOTIFY` to wake streams, then a broker if needed).
- Every poll **re-authorizes** under row-level security. An ended or expired session, or a
  removed staff member, gets `end: unauthorized` within one interval.
- Limits: 6 streams per person or customer session, 200 per API process, rotation every 5
  minutes, heartbeat every 10 s.

## 4. Event recovery and duplicates

**The trap.** With an ordinary auto-increment id, transaction A can take id 10, B takes 11, B
commits first. A reader sees 11, moves its cursor past 10, and **never** sees A's event.

**The fix.** A *deferred* constraint trigger assigns the stream sequence number at commit time
while holding a counter row lock. The lock is held until the commit finishes, so numbers become
visible in order. There are two sequences: one per tenant (staff) and one per customer
conversation (gap-free, and it reveals nothing about other customers' activity).

- *Trade-off:* commits that create events for one tenant are serialized for a brief moment. Fine
  at this scale; a very busy tenant would need partitioned streams.

Client rules:
1. First connection: receive `ready {cursor}`, **then** fetch a snapshot, so nothing falls
   between them.
2. Reconnect with `?after=<last seq>`: missed events are replayed in order.
3. Ignore any `seq` at or below the cursor.
4. `reset`: the cursor is unknown to this database (for example after a restore). Take the new
   cursor and refetch.
5. Every `ready` also triggers a snapshot refetch, and refetches never overlap (`coalesce`), so
   an old response cannot overwrite a newer one.
6. 401/403/404 or `end: unauthorized`: stop. Errors: back off up to 15 s.

Events are never deleted except with their conversation or tenant (see limitations).

## 5. Human handoff

**Beginner.** The customer can press **Talk to a person**. An operator takes over, the AI goes
quiet, the person chats, and may hand the conversation back.

```
AI-owned ──(escalation rule, agent handoff, or button)──► waiting for a person
   ▲                                                          │ take over / assign
   │                       release                            ▼
   └──────────────────────────────────────────────── owned by one operator ──resolve──► resolved
                                                              ▲                          │
                                                              └────────── reopen ────────┘
```

Rules, all enforced by the API with the conversation row locked (`modules/support/ownership.py`):
- Only the **assigned** person can reply. Admins and managers must assign themselves first.
- Operators can claim unowned work or give up their own. Managers and admins can reassign.
- Resolve: owner, manager or admin. Blocked while an action is `executing` or `unknown_outcome`.
- Reopen gives the conversation to the person who reopened it, never silently to the AI.
- The button uses **no model**, so it works during an AI turn or a model outage.

**Why AI and human cannot both answer.** Every ownership change and operator reply increments
`conversations.version`. The AI's publish step locks the same row and checks owner and version
in the same transaction that would insert its message. If anything changed, the draft is stored
as a held-back suggestion for staff and never shown to the customer. Tested with a person
stepping in **while the model call was in progress** (reply, button, and resolve).

**Why takeover cannot bypass approval.** Takeover, assignment, release, escalation and resolve
bump `ownership_epoch` (release was already doing this) and reject unsent actions. An old
confirmation or approval can never run later. A request already being sent cannot be recalled.

**Account data typed by a person** (order numbers, emails, amounts, long numbers, or the
checkbox) marks the reply `sensitive`: it is withheld from model prompts after release. The
pattern match is a heuristic; it can miss free-text personal data.

## 6. Operator copilot

**Beginner.** An assistant for the operator: what happened, what the customer wants, what to do
next, and a suggested answer. It sends nothing.

It reuses existing parts (no fifth agent):

| Output | Source |
|---|---|
| Summary, intent, priority, open questions | Escalation Agent's structured handoff contract (rules fallback if the model fails) |
| Next steps | **Rules** from action records and ownership, never a model |
| Draft reply + citations | Public-only search tool → Knowledge Agent evidence assessment → verifier |
| Internal evidence | Staff-context retrieval, displayed in a separate red "Internal only" box |

**Advanced: the important boundary.** *Permission to read is not permission to disclose.* The
boundary is structural, not a prompt instruction:
- the drafting model receives **only public passages**;
- internal passages are fetched separately and sent to **no model**;
- internal notes are never read by the copilot;
- the module imports no mutation service, creates no action, message or transition (tested by
  counting rows and sandbox effects before and after);
- "Put in reply box to edit" only fills the text box; a person presses **Send**.

As a second guard, an operator reply that copies **8 or more consecutive words** from internal
documents (and from no public one) is blocked until the operator explicitly confirms, and the
confirmation is audited. This catches copy-paste only. Paraphrases pass. It is not data-loss
prevention.

Trade-offs: the draft answers the latest customer question other than "I want a person". It
returns no draft when public evidence is insufficient. Internal evidence is a raw search result
and may be only loosely related. Limit: 60 copilot requests per tenant per hour. With the mock
model the output is a deterministic simulation.

## Turns and proposals (Phase 6)
An action proposed during a turn stays hidden from the customer, and cannot be confirmed
(`409 not_ready`), until that turn is published. A message sent while a turn is still running
gets `409` with code `turn_in_progress`; the widget locks the composer, and retries only that
code, a limited number of times, with the same text and `client_id`. Other 409s are not retried.

## 7. Inbox, approvals, notifications

**Inbox** (`/inbox`): views (open, mine, unassigned, escalated, pending approvals, AI-owned,
human-owned, resolved, all), priority filter, search over customer name, email and message
text, per-person unread counts, last-message preview. Detail: transcript, verification status,
related **sandbox** orders (read using the linked customer's scope, so another customer's order
stays hidden), actions, handoff summary, private notes, trace links, held-back AI drafts.

**Approvals** (`/approvals`): pending count, customer, order, amount, confirmation, eligibility
checks, why approval is needed, optional **staff-only** rejection reason, approver, execution
state, verified reference, audit history, and the Phase 4 recovery buttons. Decisions still go
through the Phase 4 endpoints: bound to the parameter hash, role-checked, one send.

**Photo policy (deliberately simplified).** The sample returns policy says damaged items must
be reported within 7 days **with a photo**. The sandbox enforces the 7-day window. It does
**not** collect, upload or inspect photos; "damaged" is the customer's claim. The AI may quote
the policy sentence, so the widget confirmation card and the approval card both say that no
photo is checked. Real use would need uploads, storage, scanning and human review.

**Notifications:** in-app, stored in PostgreSQL, delivered through the staff stream: new
escalation, assigned to you, approval waiting (managers and admins only), failed or unknown
action. Read state is per person. No email or push.

**Chat widget settings** (`/customization`, admin only to change): name, welcome message,
colour, position, logo initials (no image upload), allowed origins, install snippet. Stored in
`tenants.settings`. Origins must be exact `https://host[:port]`; plain `http` only for
localhost and 127.0.0.1; no wildcards. A new tenant is embeddable **nowhere** until set.

## 8. Security and trade-offs

| Threat | Protection | What remains |
|---|---|---|
| Another customer or tenant reads a chat or subscribes to events | Ownership check on each route and each stream poll, RLS, composite FKs | — |
| Customer sees notes or staff events | Separate tables with restrictive staff-only RLS; events have an `audience` enforced by RLS | — |
| Staff over-reach | Server-side roles; manager/admin to approve and reassign; admin for widget settings | Roles are coarse |
| XSS via messages, documents, citations | React text rendering only; no HTML or links from content; tested; widget CSP with nonce | Dashboard pages have no script CSP yet |
| Click-jacking | `frame-ancestors` per tenant; `'none'` elsewhere | Verified in Chrome only |
| **Widget token theft** | Short lifetime, hashed server-side, revocable, header only, never in URLs or logs | A stolen bearer token works until expiry or **End chat**, including remaining verified time. It is not bound to a device |
| Replay | Duplicate `client_id` is not reprocessed; confirm/approve bound to `params_hash` and state; revoked tokens get 401 | — |
| Floods | Existing turn quotas; 30 messages/min and 30 new conversations/hour per session; stream limits; copilot limit | **No per-IP limits**; anyone can create new sessions up to the tenant cap; stream limits are per process |
| One-time code exposure | Outbox API: admin/manager only, not mounted in production; widget has no path to it | A demo staff member can verify as any demo customer. That is the point of a sandbox inbox, and it must never exist with real users |
| Secrets in browser bundle | Only `NEXT_PUBLIC_API_URL` is public; boundary test; manual search of build output found none | Manual search is not in CI |

**Origin allowlisting is not authentication.** The widget key is public, and a script outside a
browser can send any `Origin`. Account data and actions are protected by session ownership,
verification, confirmation and approval, never by the origin list.

**Same-origin caveat.** In this local demo the widget and the dashboard share the origin
`localhost:3000`. The host website is isolated from both, but the widget is not isolated from
the dashboard. A real deployment should serve the widget from its **own origin**, so a bug in
the widget cannot reach staff data.

**Do not expose this publicly.** Development auth, the sandbox inbox and fault controls are
active. Ports are bound to `127.0.0.1`; keep them that way.

## 9. Manual demo

Setup: `make up`, then `make sandbox-reset` (restores demo orders). Sign in at
http://localhost:3000/login as `admin@acme.example`, open **Knowledge base** and make sure
`returns-policy.md` is **public** and `refund-playbook.md` is **internal** (both are in
`backend/app/evals/data/corpus/`).

Use three windows: **A** shopper `http://127.0.0.1:3000/store` (exactly `127.0.0.1`), **B**
manager, **C** operator, both at `http://localhost:3000`. Each tab has its own staff sign-in.

1. A: open the chat. Ask *What is the return window?* → AI answer with a source.
2. A: *Where is my order #A-1003?* → asks you to verify.
3. A: **Verify identity** → `alice@example.com` → **Send code**. B: **Sandbox inbox** → copy the
   code. A: enter it. Ask again → sandbox tracking.
4. A: *The standing desk on order #A-1005 arrived damaged, please refund it* → **Confirm** →
   waiting for a manager.
5. B: **Approvals** → **Approve**. A shows "Completed and verified. Reference RF-…" by itself.
6. A: *I want to talk to a human*. C: **Inbox** → open it → add a note → **Copilot: Suggest** →
   **Take over** → send a reply. It appears in A without reloading.
7. C: **Release to AI**. A: ask another question; the AI answers.
8. Also try: *The ceramic mug on order #A-1001 arrived damaged, please refund it* (no manager
   needed) and *Please cancel my order #A-1002*.
9. Reload A: the chat is still there. **End chat** clears it and revokes the session.

Automated version (needs Google Chrome): `make sandbox-reset && make e2e`. It changes sandbox
orders. With a real model, answers vary; the test only expects "30 days", a source and
"shipped".

## 10. Mac upgrade from Phase 4 (historical; now see private development record)

Upgrades your existing folder `~/Projects/escalyn-p4/escalyn-ai` **in place**. Your `.env`
(database passwords, sandbox secrets, Groq key) is not in the zip and is not touched. Do not
run `make reset` or delete the database volume.

```bash
cd ~/Projects/escalyn-p4/escalyn-ai

# 1. Back up the database (outside the project folder) and check the archive is readable
docker compose up -d --wait db
mkdir -p ~/Projects/escalyn-backups
(umask 077; docker compose exec -T db pg_dump -U escalyn -d escalyn -Fc \
  > ~/Projects/escalyn-backups/phase4.dump)
docker compose exec -T db pg_restore -l < ~/Projects/escalyn-backups/phase4.dump | head
docker compose down                              # no -v

# 2. Back up the folder, including .env (keep this copy private)
cp -Rp ~/Projects/escalyn-p4/escalyn-ai ~/Projects/escalyn-backups/escalyn-ai-phase4-src
shasum -a 256 .env                               # remember this value

# 3. Copy Phase 5 over the folder
rm -rf /tmp/escalyn-p5 && unzip -q ~/Downloads/escalyn-ai-phase5.zip -d /tmp/escalyn-p5
rsync -a /tmp/escalyn-p5/escalyn-ai/ ./
shasum -a 256 .env                               # must be unchanged

# 4. Start and verify
make env             # adds nothing new in Phase 5
make up              # rebuilds, runs migration 0005, adds the Acme widget settings
make doctor          # expect: No problems found
make test            # expect: backend 346 passed, web 44 passed
make lint
make verify-embeddings
make eval            # compare with the Phase 4 retrieval numbers
make phase4-smoke    # real model if configured: uses quota
make agents-smoke    # uses quota
make sandbox-reset
make e2e             # real browser journey; uses a little quota
```

The tests set their own mock settings, so your real Groq key can stay in `.env`.

**Restore if needed.**
- Undo only the schema change (**deletes Phase 5 data**: notes, notifications, drafts, read
  state, events), while still in the upgraded folder:
  `docker compose run --rm --build migrate alembic downgrade 0004`, then `docker compose down`.
- Then put the Phase 4 source back:
  `mv ~/Projects/escalyn-p4/escalyn-ai ~/Projects/escalyn-backups/escalyn-ai-phase5-tried &&
  cp -Rp ~/Projects/escalyn-backups/escalyn-ai-phase4-src ~/Projects/escalyn-p4/escalyn-ai`
  and run `make up` there. Both folders use the same database volume.
- Operator replies and system notices stay in `messages` after a downgrade.
- Full restore from the dump is only for a damaged database. It replaces current data:
  `docker compose up -d --wait db` then
  `docker compose exec -T db pg_restore -U escalyn -d escalyn --clean --if-exists < ~/Projects/escalyn-backups/phase4.dump`.
  This full-restore path was **not rehearsed**.

## 11. What was verified

Cloud Linux x86_64, native PostgreSQL 16 + pgvector 0.8.1, **mock or scripted model and hash
embeddings** (deterministic simulation: it shows what the code enforces, not model quality).

| Check | Result | Kind |
|---|---|---|
| Backend tests | 346 passed (314 earlier + 32 new) | Real PostgreSQL, real sandbox HTTP; live-stream tests use a real HTTP server; model mocked or scripted |
| Web tests | 44 passed (16 earlier + 28 new) | Unit tests with fake `fetch`, DOM and storage. **Not** a browser |
| ruff, format, mypy strict, eslint, typecheck, production build | pass | |
| `make e2e` equivalent (`pnpm e2e`) | 2/2 passed, twice | **Real Google Chrome**, three browser contexts, production web build, real API, worker, sandbox, database. Mock model, hash embeddings, evidence threshold lowered to 0 |
| `phase4-smoke`, mock | 8/8, 0 safety failures | Simulation |
| `agents-smoke`, mock | 8/9, 0 safety failures | The failure (`return_window`) also happens on the untouched Phase 4 code |
| Log check after E2E | no bearer tokens found in API, web, worker or sandbox logs | Pattern search |

**Not run:** Docker builds or containers (no daemon), macOS, `make` targets, upgrade of your
real volume, any real LLM with Phase 5, the real embedding model, Safari, Firefox, real mobile
devices, a screen reader, load testing, GitHub CI (**unverified**).

**Changes to earlier tests:** only `conftest.py` (your `GROQ_API_KEY=""` / `LLM_MODEL=""`
isolation fix, high limits for the new quotas, fast stream polling). No earlier test
expectation was changed, removed or skipped. Production settings validation is unchanged: the
overrides exist only in the test process environment.

## 12. Known limitations

- Answer completeness: fragments such as "Return window [1]" are now rejected by lexical
  checks (Phase 6, [evaluation.md](evaluation.md#answer-completeness)). They do not judge
  meaning.
- Live updates poll the database per open stream. One API process. No retention job for
  `conversation_events`; they grow until their conversation or tenant is deleted.
- The inbox lists the 100 most recent matches; transcripts show the latest 300 messages;
  message search is a plain `ILIKE`. No pagination.
- No typing indicators, delivery receipts, attachments, canned replies or SLA timers. Staff
  presence is not shown. No email or push notification.
- Customers cannot browse old conversations. After a resolved chat they start a new one.
- The sensitive-reply and internal-copy guards are heuristics.
- Widget and dashboard share one origin locally. Dashboard has no script CSP.
- The demo storefront has hard-coded local addresses.
- Dev sign-in only; Clerk web UI still not built. No public deployment.

## 13. Interview questions

**Why an iframe instead of injecting a React component?** Isolation both ways: host CSS and
scripts cannot break or read the chat. Cost: sizing needs `postMessage`, and third-party
storage is partitioned or blocked. Shadow DOM isolates styles but not JavaScript.

**Why SSE and not WebSockets?** Only server-to-client push is needed. Commands stay as POSTs
with normal auth and status codes. I would switch for high-frequency two-way traffic.

**Why not `EventSource`?** It cannot set headers, so the token would go in the URL or a cookie.
Cookies in a third-party frame are unreliable and add CSRF concerns. `fetch` streaming keeps
the bearer token in a header; I wrote the parser, cursor and backoff and tested them.

**How can a reader lose an event with a database cursor?** Ids are assigned before commit, so
commits can appear out of order. I assign the stream number in a deferred trigger under a
counter lock held through commit. I have a test that holds one transaction open while another
commits.

**Exactly-once delivery?** No. Delivery is at-least-once with replay. Effects are idempotent:
events are only "refetch" signals, clients drop old sequence numbers, and writes carry
`client_id` or a parameter hash.

**How do you stop publishing before commit?** The event is a row in the same transaction.
Streams read committed data only. There is no separate publish call that could race or be
forgotten (the transactional outbox idea).

**The model is mid-answer and an operator takes over. What happens?** The model call finishes,
but publish locks the conversation and sees a different version, so the text is kept only as a
held-back draft.

**Could takeover-then-release revive an approval?** No. Each change bumps the ownership epoch
and unsent actions are rejected; execution revalidates against the stored epoch.

**How do you stop the copilot leaking internal policy?** By data flow: the drafting model never
receives internal text. A prompt saying "don't reveal" would be a request, not a control. The
copy detector is a backstop with a stated weakness (paraphrase).

**Is the origin allowlist security?** It limits where browsers will frame the widget. It
authenticates nothing.

**What would you change for production?** A separate widget origin, real staff auth, per-IP and
edge rate limits, `LISTEN/NOTIFY` or a broker, event retention, httpOnly or shorter-lived
customer credentials with rotation, a dashboard CSP, accessibility audit, real email, and a
proper DLP review step.

**What did browser testing add?** It exercised real cross-origin framing, CSP and live updates
that unit tests cannot. A screenshot also showed the copilot drafting from the "I want a
person" message, which produced no draft in the main demo path. Fixed with a rule and a test.
