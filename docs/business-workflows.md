# Business workflows (Phase 4)

How Escalyn AI changes things (cancel, refund, ticket) without letting a language model decide
that it may.

**Everything here is SANDBOX.** No real store, payment or message is involved.

Sections 1-2 are for beginners, 3-10 are the engineering, 11-13 are limits and interview practice.

## 1. The one idea

> The model may **suggest**. Python code **decides**. The commerce system's records are the
> **truth**.

Think of a bank teller. The teller can fill in a withdrawal slip (a proposal). The bank's rules
check it. You sign it. Large amounts need a manager. Afterwards the teller checks the ledger
before saying "done". If the line to head office drops halfway, the teller does not just try
again: first they check whether the money already moved.

## 2. The parts

```
Browser ─► API (FastAPI) ─► LangGraph: Supervisor ─► Knowledge / Transaction ─► Escalation
                │                                          │ proposes only
                │                                          ▼
                │                        Policy engine (pure Python) ─► actions table
                │  customer Confirm / manager Approve            │
                ▼                                                ▼
          Action workflow graph:  gate (interrupt) ─► execute ─► report
                                                       │
                                  CommerceAdapter (typed, HTTP, signed token)
                                                       ▼
                                  SANDBOX commerce service (own DB role and schema,
                                  own authorization, own idempotency, fault injection)
```

The same four agents as Phase 3. No new agent: policy, execution and verification are
deterministic code, because there is nothing for a model to "reason" about there.

| Code | Job |
|---|---|
| `sandbox/` | The pretend store. Runs as its own process |
| `app/modules/integrations/commerce.py` | The only way the app talks to the store |
| `app/modules/actions/policy.py` | Rules. No database, network or model |
| `app/modules/actions/service.py` | Propose, confirm, cancel, approve |
| `app/modules/actions/executor.py` | Send, verify, reconcile, retry |
| `app/modules/actions/workflow.py` | Durable pause and resume |
| `app/modules/actions/outcomes.py`, `replies.py` | Customer messages and handoffs, written by code |
| `app/modules/verification/` | Sandbox one-time code |

**Why a separate service?** Calling a function can't time out, return HTTP 500 or succeed while
you never hear back. HTTP can. Those are the hard parts of integrations. The cost is one more
container. To use Shopify later, you write another adapter.

## 3. Who is the customer? (verification and authorization)

1. The chat starts anonymous. Policy questions work; account questions do not.
2. The customer enters an email. The store looks it up and a 6-digit code goes to the
   **sandbox inbox** (a stand-in for email). The reply is the same whether or not the email
   exists. For unknown emails a dummy challenge is stored.
3. The code is stored as an HMAC. It lasts 10 minutes and allows 5 guesses. Limits: 3 codes per
   chat session per 10 minutes, 5 per email per hour, 100 per tenant per hour, 10 wrong guesses
   per email per hour.
4. On success the **server-side session row** is marked verified for 4 hours. A session cannot
   switch to a different customer.

Tenant, customer and session come from the database and the signed session token. An order
number typed by a user or produced by a model is only a *request*. Ownership is checked:

1. by the app's policy engine, and
2. again by the store, which reads the customer from a short-lived token signed by the API with
   a scope (`orders:read`, `orders:write`, `identity`, `inbox`, `faults`). The browser and the
   model never hold that token.

Someone else's order and a non-existent order give the same answer, so order numbers can't be
probed.

Knowledge retrieval for customers is still **public documents only**.

## 4. Tools

| Tool | Kind | What it can do |
|---|---|---|
| `lookup_customer`, `get_order`, `track_order`, `check_refund_eligibility` | read | Return store data for the verified customer |
| `request_refund`, `cancel_order`, `create_support_ticket` | mutating | Create a **proposal** only |

Models choose an operation and may mention an order. Code takes the order reference from the
customer's own message, picks items by matching names, and takes the amount from the store's
eligibility result (or a smaller amount the customer asked for). The model supplies no customer
id, no tenant id, no price and no idempotency key.

## 5. Policy engine

Pure function: `evaluate(facts, config) -> decision`. Checks run in order and stop at the first
failure. Every check is saved in `policy_decisions` with pass/fail and a reason.

| Check | Question |
|---|---|
| `tenant_isolation` | Does the data belong to this organization? |
| `customer_identity` | Is the session verified right now? |
| `agent_tool_permission` | May this agent propose this? |
| `input_schema` | Are the parameters valid and complete, with no extra fields? |
| `resource_ownership` | Is it this customer's order? |
| `cancellation_eligibility` | Only `processing` orders can be cancelled |
| `refund_eligibility` | Does the store say these items can be refunded? |
| `damage_report_window` | Reported within 7 days of delivery? |
| `refund_amount_within_refundable` | No more than is still refundable? |
| `refund_platform_limit` | Above $1,000: never automated, goes to a person |
| `approval_threshold` | Above $100: needs a manager or admin (this check adds a requirement; it doesn't reject) |
| `rate_limit` | At most 5 proposals per customer per action type per hour |
| `duplicate_action` | Is the same operation already open or done? |

Refunds and cancellations always need the customer's confirmation. A support ticket changes no
money or order, so it needs neither confirmation nor approval.

Retrieved policy text **explains** rules to the customer. It is never read by the engine. Limits
come from server settings and facts come from the store. A poisoned document can't raise a limit.

**Checked again just before sending** (after any pause, crash or role change):
`conversation_ownership`, `parameters_unchanged`, `customer_confirmation`, `human_approval`,
then the whole policy again with fresh store facts and current verification. The approver must
still be a manager or admin. If a refund now needs approval and has none, it is refused.

## 6. State machine

```
proposed ─► awaiting_confirmation ─► awaiting_approval ─► authorized ─► executing ─► succeeded
   │                │                       │                 │             ├──────► failed
   └────────────────┴───────────────────────┴──► rejected ◄───┘             ▼
                                                          failed ◄── unknown_outcome ─► succeeded
                                                     unknown_outcome ─► authorized (staff retry only)
```

`proposed` can also go straight to `awaiting_approval` or `authorized` (a ticket).
`authorized` can go to `failed` if the store is unreachable before anything is sent.
`succeeded`, `failed` and `rejected` are final.

Enforced twice:

* **In code:** a guarded update (`... WHERE state = :expected`), so two workers can't both move it.
* **In Postgres:** a trigger allows only the arrows above and makes the identity, parameters and
  recorded authorization unchangeable. `CHECK` constraints forbid a runnable state without a
  confirmation or approval **of the same parameter hash**. A partial unique index allows only one
  open action per `(tenant, type, resource)`.

So even a bug in the application cannot skip approval. Every change adds an
`action_transitions` row (who, from, to, why).

**Binding.** `params_hash` covers tenant, customer, action type, resource and parameters. Confirm
and Approve send back the hash the person saw. Parameters are never edited: a different amount
is a **new action** with no authorization. Waiting requests expire (30 minutes to confirm,
2 hours to approve).

**Human takeover.** Taking over, releasing or escalating raises the conversation's
`ownership_epoch`. Takeover withdraws all unsent actions. An old action can't come back to life
after a release. A request **already in flight cannot be recalled**; its result is recorded,
and the AI stays quiet.

**Since Phase 6:** a proposal created by a turn that is still running (or interrupted) is not
shown to the customer and cannot be confirmed until the turn is published.

## 7. Pause and resume (LangGraph)

The chat turn ends as soon as a proposal exists, so the customer can keep talking. Each action
then has its **own** graph thread: `tenant:conversation:action-<id>`.

`gate` calls `interrupt()` while the action waits. Confirm or Approve first commits to the
database, then resumes the graph. **The resume value is ignored.** The gate re-reads the row, so
resuming can never grant permission. After a crash, `advance()` continues from the checkpoint. A
session advisory lock serializes resumes, with no transaction left open.

**Why not pause the chat turn?** A paused turn would block new messages and hold the
conversation's turn lock for hours. The trade-off is a second, small graph.

## 8. No duplicates (idempotency)

An **idempotent** request can arrive twice and happen once.

* Action id = `uuid5(tenant, turn : type : resource)`. A rerun of the same turn after a crash
  finds the same action.
* Key = `esc-` + a UUID derived from the action id. It is stored on the row and **reused** for every
  send and lookup of that action.
* A **separate, legitimate** later request is a new turn, so it gets a new key (for example a
  second refund for another item). A repeat of something still open or already done is refused as
  a duplicate.
* App layer: unique key, one-open-per-resource index, a per-customer lock while proposing, and a
  claim step (`authorized → executing` with a lease and token) that only one caller can win.
* Store layer: `sb_idempotency` stores the key, a request fingerprint and the response in the
  same transaction as the change. Same key + same request returns the saved response. Same key
  + different request is rejected. The store also refuses to cancel or refund twice.

No database transaction is open while calling the store or a model. The pattern is: short
transaction to claim, HTTP call with no transaction, short transaction to record.

## 9. When things go wrong (verification and reconciliation)

| What happened | Result |
|---|---|
| Never connected (request not sent) | `failed` on the first send; `unknown_outcome` on a retry, because an earlier send might still land |
| Store gave a definite "no" | `failed` |
| HTTP 500, 503, timeout, lost response | `unknown_outcome`, then one automatic reconcile |
| Success reply, but the re-read disagrees or can't be read | `unknown_outcome` |
| Success reply and the re-read matches | `succeeded`, `verified: true` |

**Post-action verification:** after any success reply the app reads the record again (order
status, refund amount and status, or ticket) and compares it with what was authorized.

**Reconcile** only *reads*: "what happened to key X?"

* Store has a success → verify → `succeeded`.
* Store has a definite rejection → `failed`.
* No record → **stays `unknown_outcome`**. "Not found yet" is not proof of failure.

**Retry** is a manager or admin button. It reconciles first and only re-sends if there is no
record, with the **same key**, after all checks pass again. At most 3 sends in total. Nothing
retries mutations automatically. A process that dies while `executing` leaves a 60-second lease.
After it expires, reconcile (never resend) is the first step.

A success message is written by code and only from a verified `succeeded` action
(`outcome_text` raises an error otherwise). The output guard also removes completion claims
from model-written answers. Failed or unknown outcomes hand the conversation to a person with a
structured, rule-written handoff: the action history, what completed, and the next step.

### Failure demos
Admin only, not available in production, per tenant. `GET/PUT/DELETE /sandbox/faults`:
`http_500`, `unavailable`, `timeout`, `delay`, `commit_then_timeout` (the change **is** made,
but the reply never arrives).

## 10. The five workflows

Demo customer: `alice@example.com` (Acme).

| | Say | What happens |
|---|---|---|
| A Tracking | Where is my order #A-1003? | verify → ownership → verified tracking data |
| B Damaged refund | The ceramic mug on order #A-1001 arrived damaged, please refund it | Knowledge quotes the damage policy and Transaction reads the order → policy → $24 proposal → Confirm → execute → verify |
| B with approval | …standing desk on order #A-1005… | same, plus manager approval ($249) |
| C Cancel | Please cancel my order #A-1002 | eligibility → Confirm → execute → verify |
| D Escalate | Please cancel my order #A-2002 (Bob's) | nothing proposed → structured handoff |
| E Failure | arm a fault, cancel A-1008 or A-1009 | no false success, no duplicate; reconcile or retry |

Other orders: A-1003 shipped (can't cancel), A-1004 damage window expired, A-1006 already
cancelled, A-1007 already refunded, A-1010 above the hard limit.
`make sandbox-reset` restores them.

## 11. Data retention and abuse limits

* A database trigger deletes LangGraph checkpoints **in the same transaction** that deletes a
  conversation or a tenant. `make delete-tenant TENANT=slug` also removes the tenant's sandbox
  data. Deletion is blocked while a turn is live or an action is `executing` or
  `unknown_outcome` (`--force` overrides for tenants).
* The worker purges every 10 minutes: finished work after 24 hours, and orphaned checkpoints at
  once. A stalled turn is abandoned after 7 days and then ages out (about 8 days in total).
* The same job closes never-sent requests that nobody answered (`rejected: expired`).
  `unknown_outcome` actions are **kept until reconciled**, along with their checkpoints. These
  checkpoints hold only ids and state.
* Messages, actions and audit rows are business records, and are kept until the conversation or
  tenant is deleted.
* Quota protection: 12 turns per session per minute, 30 per tenant per minute, 200 per tenant
  per day, 300 new sessions per tenant per hour. Refused turns return 429 and make no model call.
* Database roles: API, worker and sandbox each have their own restricted role. The sandbox role
  can't read app tables, and the app role can't read sandbox tables.

## 12. Limits (be honest about these)

* Sandbox only. No real store, payments, email or SMS.
* **Not ready for public exposure.** No staff production sign-in UI, no per-IP limits, no abuse
  or deployment hardening. The quota limits are not full abuse protection.
* In development, managers and admins can read one-time codes in the sandbox inbox. That is the
  demo's "email" and would let staff pose as a customer. Sandbox tool routes are not mounted in
  production.
* A takeover cannot recall a request already sent.
* After verification expires, the same chat session can still see its earlier messages. It can't
  see actions, run operations or reach conversations from other sessions.
* Understanding relies on the model plus simple rules (item matching, damage keywords, English).
* The 0.65 evidence threshold is still **provisional**.
* The mock model is keyword rules. Its results say nothing about a real model.

## 13. Interview questions

**Why not let the agent call the refund API?** A model can be wrong or manipulated by text. Rules
that move money must be deterministic, testable and logged. The agent emits a proposal; code
authorizes.

**What stops approval bypass?** Server-side role checks inside the deciding transaction, a hash
binding, re-validation before sending, and Postgres constraints and a trigger as the last line.
The graph's resume value carries no authority.

**Approved refund, then the amount changes?** Parameters are immutable (trigger). A change is a
new action with a new hash and no approval.

**The refund request times out. What now?** Mark `unknown_outcome`, ask the store about the same
idempotency key, and verify. Never assume failure, never send with a new key.

**Why isn't "not found" treated as failure?** The first request may still be in flight. A
staff retry reuses the key, so even if both arrive, the store applies one.

**Two Confirm clicks at once?** Row lock and guarded transition: one wins. The claim step lets
one sender proceed. The store's key is the second barrier.

**Is this exactly-once?** No network gives that. It is at-least-once delivery with an
idempotent receiver, which gives **effectively-once** effects. It depends on the store honoring
keys. With a real provider you must confirm that, and how long it keeps them.

**Crash between the store's success and your database write?** The row stays `executing` with a
lease. Recovery reconciles by key and verifies.

**Why a database transaction around nothing slow?** Holding locks during HTTP or model calls
exhausts connections and blocks takeover.

**How do you know the tests would catch a broken safeguard?** Mutation testing: remove a
safeguard on purpose and confirm a test fails.

**What would change for production?** Real identity provider and email delivery, the real
store's adapter and webhooks, an automatic reconciliation sweeper with alerts, per-IP and
global abuse limits, secrets management, and a security review.
