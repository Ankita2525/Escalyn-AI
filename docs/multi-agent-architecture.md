# Multi-agent architecture (Phase 3, with Phase 4 changes)

> **Phase 4 update.** The four agents and the turn graph are unchanged. Where this document says
> business tools return `unavailable`, or that checkpoints are never removed, it describes Phase 3.
> Now: read tools call the SANDBOX store for verified customers; mutating tools only create
> proposals; execution, approval and verification are deterministic code in a separate per-action
> graph. See [business-workflows.md](business-workflows.md).

Read top to bottom. Sections 1-3 are for beginners, 4-9 are the engineering, 10-12 are
trade-offs, limits and interview practice.

**Evidence status:** automated tests use a deterministic mock model, scripted replies and hash
embeddings against real Postgres. The user ran a small real-model (Groq) smoke on Phase 3
(recorded during development; see engineering-evidence.md for the published figures); it is not a benchmark and does not cover Phase 4.

## 1. The idea in one minute
A single prompt that routes, searches, acts and escalates is hard to limit and hard to debug.
Here each job has its own agent with its own instructions, output schema and tool list.
Ordinary code, not a model, decides what any of them is allowed to do.

| Agent | Job | Output schema | Tools |
|---|---|---|---|
| Supervisor | intent, routing, delegation, reply assembly | `RoutingDecision`, `SynthesisPlan` | none |
| Knowledge | judge public passages, make quoted claims | `KnowledgeAssessment` | `search_knowledge` |
| Verifier (a check, not a fifth agent) | does the quote support the claim and answer the question? | `GroundingVerdict` | none |
| Transaction | map a request to one typed operation | `TransactionPlan` | business tools, all unavailable until Phase 4 |
| Escalation | brief the human who takes over | `HandoffDraft` | none |

## 2. Words you need
- **Graph:** steps (nodes) joined by edges. Some edges depend on the state.
- **State:** a typed dictionary that every node reads and partly updates.
- **Reducer:** the rule for merging two updates to one state key.
- **Checkpoint:** the state saved to Postgres after each step.
- **Grounded:** each fact in a reply is tied to retrieved text that supports it.

## 3. One turn, end to end

    customer message
      └─ short tx: lock conversation → save message → version+1 → create run (lease) → COMMIT
    START → guard_input ─┬─ mandatory rule ─────────────────────────────┐
                         └─ supervisor ─┬─ Send(knowledge)  ─┐         │
                              ▲         ├─ Send(transaction)─┴→ review ─┼→ escalation ─┐
                              └──────────┼──────────────────────┘       │              │
                                         └─ synthesize ─────────────────┘              │
                                                └──────────────→ output_guard → publish → END

Code: `backend/app/modules/agents/graph.py`. The turn lifecycle is in `runtime.py`.

## 4. Orchestration
- **One routing call.** The model returns `mode` = single, sequential, parallel, direct or
  escalate. A validator rejects contradictions, such as "parallel" with one target.
- **Parallel** means two `Send` objects in one graph step. Both run concurrently and `review`
  waits for both. A test proves it: each agent's model call blocks until the other starts.
- **Sequential** dispatches one task, returns to the supervisor, then dispatches the next with
  the earlier result (status and claims only, never raw documents).
- **Dynamic delegation:** an agent can set `follow_up` to ask for a colleague. The supervisor
  schedules it in code, and an agent that already ran is never asked again.
- **State merging:** `results` accepts one value per agent and raises on a conflicting second
  write. `escalation_reasons` is a sorted union. `signatures` appends.
- **Synthesis** only chooses the order of already verified claims (and only if there are two or
  more). Code writes the final text, so synthesis cannot invent a fact.

## 5. Budgets and loop prevention
Per turn: 6 agent hops, 10 model calls, 8 tool calls, 12,000 tokens, 45 s deadline, 20 s per
model call, graph recursion limit 25, hard timeout at deadline + 10 s. A repeated
`agent + query` signature is a loop. Exhaustion escalates to a person.
The token budget is checked from reported usage, so one call can overshoot it. The mock reports
no tokens, so that limit does nothing in mock mode.

## 6. Model providers and failures
`LLMProvider` is a small protocol with two implementations: a labeled **mock** (keyword rules,
refused in production) and **Groq** over plain HTTP with strict JSON schemas. Model ids come
from configuration, with optional per-role overrides. Pydantic validates every reply again.

| Failure | Behaviour |
|---|---|
| 429, 5xx, timeout | up to 2 retries; honours `Retry-After` only if it fits the deadline |
| 401, 404 and other 4xx | no retry |
| invalid JSON or schema | one repair attempt that names fields, never echoes values |
| still failing | hand off with a rule-built summary and no further model call |
| verifier fails | no unverified claim is published |

## 7. Grounding: why a citation is not enough
Phase 2 manual testing found the correct passage for "How long do I have to return an item?"
ranked fourth. So rank is never treated as relevance. Four layers:
1. The Knowledge agent gives a verdict on **every** retrieved passage.
2. Code checks each claim: the ref exists, the quote is verbatim (3+ words), numbers appear in
   the quote, negation matches, at least half the content words are covered, and there are no
   new links and no claimed actions.
3. A separate verifier call must return `supported` **and** `answers_question`. A missing
   verdict counts as no.
4. At publish time, code confirms each cited chunk is still current and public.

**The lesson the mock teaches:** it answers the return question with a different passage
(about another time limit). The quote is real, public and verbatim, so layer 2 passes. Only a
real relevance judgment (layers 1 and 3) can catch it, and the mock's is word matching. This is
kept visible on purpose. Layers 1 and 3 are **unverified with a real model**: run
`make agents-smoke`.

Weak evidence means abstain: if retrieval is below the Phase 2 gate, no knowledge model call
happens. A second consecutive failed turn escalates. The 0.65 threshold is still provisional.

### Completeness (Phase 6)
A true, cited claim can still say nothing ("Return window [1]") or drop a condition.
Deterministic checks reject labels, restore or remove claims that lost facts, find unanswered
parts of a question, allow one bounded retry (multi-agent only), then answer partially or
abstain. The single baseline and the copilot use the same checks. Details and limits:
[evaluation.md](evaluation.md#answer-completeness).

## 8. Safety
**Rule: the model proposes, code authorizes.**
- Retrieval audience is hard-coded to `public` in the tool, enforced again by Postgres RLS, and
  asserted on the result. No tool argument can change tenant or audience.
- Per-agent tool allowlist plus strict input models. Unknown tools and extra fields are refused.
- Business tools have **no handler**. They return `unavailable`; the reply says nothing changed.
- Order references are kept only if the customer typed them.
- Documents and messages are wrapped as untrusted data with `<` and `>` escaped. Regex injection
  detection is only logged. The real defense is that obeying an injection grants no new power.
- Mandatory escalation rules (human request, legal threat, safety incident, fraud report) run
  before any routing model and cannot be overridden by it.
- Traces store metadata only. No prompts, document text or reasoning; Groq reasoning output is
  switched off.

**Tenant isolation of checkpoints.** LangGraph's tables have no tenant column. Thread ids are
`tenant:conversation:turn`, RLS compares the prefix with `app.tenant_id`, each turn uses its own
connection pinned to one tenant, and the worker role has no access.

## 9. Concurrency, takeover and recovery
No database transaction is open during a model call (a test checks this from inside the call).
- **One turn per conversation:** a partial unique index. A second message gets HTTP 409.
- **Lease and fencing:** a run is owned for 90 s by a random token. Publish requires that token,
  so a slow old process cannot publish after another one took over.
- **Publish** is one transaction. It locks conversation then run, and requires: owner is AI,
  not resolved, version unchanged, evidence still public. Otherwise the draft becomes an
  operator-only suggestion.
- **Why a version and not just the owner?** Take over then release leaves owner = AI again.
  The version still changed, so the stale reply is blocked (the "ABA" problem).
- **Recovery:** `durability="sync"` saves each step. In parallel, the finished branch's writes
  are kept and only the crashed branch reruns. After 3 attempts, rules hand off to a person.
- Recovery is **manual**: `POST /runs/{id}/resume`. No background job scans for dead runs.
  A node that crashed midway runs again, so Phase 4 actions must be idempotent.

## 10. Single-agent baseline
`AGENT_MODE=single` does retrieval plus one combined call. It shares retrieval, deterministic
grounding checks, tools, escalation rules and publish protection, but **has no verifier call**
and searches with the whole message. Phase 6 should compare both with a real model on quality,
latency, tokens and cost. Mock smoke scores say nothing about which design is better.

## 11. Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Supervisor graph, not free agent chat | bounded, testable, traceable | less flexible |
| Code assembles replies | no new facts at synthesis | stiffer wording |
| Separate verifier call | catches irrelevant or unsupported claims | more latency and tokens; same-model errors can correlate |
| Strict deterministic checks | cheap, predictable | English-only; may reject good paraphrases ("thirty" vs "30") |
| Own provider protocol, not LangChain chat models | small, exact control of errors and fields | we maintain each adapter |
| Thread per turn | small checkpoints, no state bleed between turns | history is reloaded from messages |
| Synchronous JSON reply | simple, testable | customer waits; no streaming yet |
| Postgres for checkpoints and locks | no new infrastructure | one connection per turn |

## 12. Known limits
- No real-model results. Mock and hash embeddings measure wiring, not quality.
- Only `search_knowledge` is implemented (no `retrieve_document` or `retrieve_policy`).
- No detection of two public documents that contradict each other.
- No `interrupt()` confirmation flow: there are no actions to confirm until Phase 4.
- A **public** document with bad text can be quoted if it appears to answer. Control who publishes.
- The fraud rule also fires on questions that merely mention fraud (errs toward a human).
- Checkpoints hold message text and public passages. They are never pruned, and deleting a
  conversation or tenant does **not** delete them. Fix before real customer data.
- No rate limiting: a public message can now spend model quota. Keep the demo local.
- No OpenTelemetry. Traces are rows in `trace_events`.

## 13. Interview questions
**Why multi-agent at all? Is it better?** It separates permissions, schemas and failures, and
allows parallel work. I have not shown it is more accurate; that needs the Phase 6 comparison
against the baseline. It costs more model calls.

**How do you know parallel execution is real?** A test makes each branch wait for the other to
start. Sequential execution would time out. The trace also shows overlapping start times.

**What happens if two parallel agents write the same key?** The reducer raises. Silent
last-write-wins would hide a bug.

**How do you stop loops?** Hop, call, token and time budgets, task signatures, no re-asking an
agent that ran, and the graph recursion limit as a backstop.

**A citation exists. Is the answer grounded?** Not necessarily. See section 7: a verbatim quote
can answer a different question.

**What stops prompt injection?** Nothing guarantees a model ignores it. The design limits what
obedience can do: public data only, allowlisted tools, no business handlers, validated enums,
output checks.

**Operator takes over while the model is generating. Then what?** Takeover bumps the version.
Publish re-reads under a row lock, sees the change and stores a suggestion instead.

**Why not hold a lock during inference?** It would pin a connection for seconds and block the
operator's takeover. Optimistic version check plus a short locked publish.

**The process dies mid-turn?** The lease expires; resume continues from the checkpoint. Finished
steps are not repeated. The in-flight node is, so side effects need idempotency keys.

**Can the model approve a refund?** No. There is no code path. In Phase 4 a policy engine and
human approval decide, and the reply may claim success only from a verified execution result.

**How did you test the tests?** I removed protections one at a time (takeover check, version
check, evidence re-check, quote check, tool allowlist, public-only retrieval) and confirmed the
matching tests fail.
