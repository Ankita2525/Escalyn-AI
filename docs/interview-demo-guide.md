# Interview demonstration guide

Everything runs locally against a **simulated** store. Say so up front: orders, refunds, payments and emails are sandboxed, and this build is a local portfolio project, not a hosted product.

**What you are showing.** *Escalyn AI* is a B2B platform a business embeds in its website. *Acme Store* is a fictional client business. The chat widget is the end-customer experience; the dashboard is where the business's staff work.

## Setup (before the interview)
```bash
make up                          # LLM_PROVIDER=mock (default) is free; groq makes real calls and spends free-tier quota
make sandbox-reset               # fresh demo orders
```
Rehearsal note: an organization is limited to 200 AI turns per rolling 24 hours (HTTP 429 beyond that, by design). Avoid over-rehearsing with the mock before the real demo.

| Window | URL |
|---|---|
| Customer: the fictional client's site (**use 127.0.0.1**) | http://127.0.0.1:3000/store |
| Staff (separate window or private profile) | http://localhost:3000/login |
| Public product page | http://localhost:3000/ |

**Identities.** Staff (pick a role card): Ada Admin `admin@acme.example`, Max Manager `manager@acme.example` (Support manager), Olive Operator `operator@acme.example` (Support specialist). Under "Other demo identities": `admin@globex.example` (another organization), `founder@new.example` (onboarding).
**Customers:** Alice `alice@example.com` owns A-1001 to A-1009 (A-1003 shipped, A-1005 a $249 standing-desk order that needs approval); Bob `bob@example.com` owns A-2001 (delivered) and A-2002 (processing).
Verification codes are read in the staff window: *Customer operations → Sandbox inbox*.

## Two windows, one conversation
Open the customer window and the staff window side by side. The staff Inbox updates live (server-sent events), the widget updates live, and approvals reach the widget without a reload. That is the real-time story; nothing is faked on the page.

## 3-minute demonstration
1. **Landing page** (15 s): the headline and what it is; mention the sandbox.
2. **Store → support section** (30 s): press *Start exploring customer support*. Click *Store policies* (it only fills the box) and send: the answer cites a source chip; open it.
3. **Verification and continuation** (60 s): in the widget choose *Track my order*, finish the number `#A-2002`, send. The assistant asks you to verify. *Verify identity* with `bob@example.com`; in the staff window read the code in the Sandbox inbox and enter it. Press **Continue checking my order**: the held question is sent once and the real status for A-2002 comes back.
4. **Handoff** (45 s): *Talk to our team → Request a support specialist*. The widget says it is **waiting** (no one is claimed present). In the staff window as the Support specialist: Inbox → the conversation → **Take over** → reply. The customer sees it instantly; reply from the customer and it appears for staff. The AI stays silent while a person owns the conversation.
5. **Close** (30 s): open *AI intelligence → Traces* to show the recorded execution map; one sentence on what is real (the software and live communication) and what is simulated (commerce).

## 8-minute technical demonstration
Add these in order; each takes about one minute.

**A. Grounded answer and trace.** Ask "What is the return window?" Show the cited quote, then *Traces*: select the turn, click stages in the **Agent Intelligence Map**. Explain: input guard, supervisor routing, knowledge specialist with a separate verifier, review, synthesis, output guard, publish. Not every agent runs on every request, and stages without events are shown as "did not run". **Replay** only highlights recorded events; it calls no model or tool. With `LLM_PROVIDER=groq` this is a real model; the trace banner says whether a turn was mock or real.

**B. Cross-customer boundary.** As the verified Bob, ask `Where is my order #A-1003?` (Alice's order). The assistant cannot find it on his account and reveals nothing. Ownership is enforced by the application and again by the store, not by the model.

**C. Refund with manager approval** (verify as Alice `alice@example.com`). Say: "The standing desk on order #A-1005 arrived damaged, please refund it." Eligibility and ownership are checked, a $249.00 refund is *proposed*, press **Confirm** (bound to the exact parameters). It is above the $100 limit, so it waits. Staff as Max Manager: *Customer operations → Approvals* shows the checks and timeline; press **Approve** (never automatic). The widget then shows "Completed and verified. Reference RF-…" only after the backend re-reads the result; *Decision history* has the audit trail. No real money moves.

**D. Voice (optional).** Admin: *Administration → Chat widget* → enable *Voice input and read-aloud* → Save. Customer: *Speak*, accept consent, speak a policy question, *Stop and transcribe*, edit, then **Send** yourself, then *Listen*. State plainly: nothing is auto-sent, a spoken "yes" never confirms an action, account data is never read aloud, processing is local. The Phase 8C physical-microphone check was manual and done once; the automated test uses a fake microphone. Turn voice off afterwards.

**E. AI Performance Lab.** *AI intelligence → Analytics* (bottom). Quote the recorded benchmark and its caveat: both designs passed 8 of 8; single-agent used 11 calls, 7,645 tokens and a 666 ms median versus 23, 15,079 and 2,097 ms for multi-agent. "A small scripted benchmark: it does not show general reliability or that multi-agent is better." Point out the earlier incomplete, quota-limited run, kept and labelled.

**F. Admin and platform view.** *Administration → Chat widget* (live preview marked unsaved until saved; *Open actual customer chat* uses this organization's own key; the storefront link appears only for Acme). Sign in as `admin@globex.example` to show a second tenant cannot see Acme's data. Mention MCP access (scoped, revocable credentials) and website ingestion (crawled pages stay internal until an admin publishes the reviewed text).

## If asked
- *Why multi-agent?* Bounded routing and an independent verifier; and be candid that the recorded benchmark shows a cost, not a win.
- *What is production-ready?* Not this build: see [production-readiness.md](production-readiness.md). Authentication, abuse limits, session storage, secrets and demo isolation must change before hosting.
- *What is real versus simulated?* Real: the application, database, row-level security, live communication, local speech models, and (when configured) the model inference. Simulated: the commerce service, payments and email.

Evidence for every number: [engineering-evidence.md](engineering-evidence.md). Architecture: [system-architecture.md](system-architecture.md).
