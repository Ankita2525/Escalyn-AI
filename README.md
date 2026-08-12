<p align="center">
  <img src="./docs/escalyn-banner.svg" alt="Escalyn AI — Agentic Customer Support Platform" width="100%" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Next.js-15-000000?style=for-the-badge&logo=nextdotjs&logoColor=white" alt="Next.js 15" />
  <img src="https://img.shields.io/badge/React-19-20232A?style=for-the-badge&logo=react&logoColor=61DAFB" alt="React 19" />
  <img src="https://img.shields.io/badge/TypeScript-5-3178C6?style=for-the-badge&logo=typescript&logoColor=white" alt="TypeScript" />
  <img src="https://img.shields.io/badge/Convex-Realtime-EE342F?style=for-the-badge" alt="Convex" />
  <img src="https://img.shields.io/badge/OpenAI-Agentic_AI-412991?style=for-the-badge&logo=openai&logoColor=white" alt="OpenAI" />
  <img src="https://img.shields.io/badge/Clerk-Auth-6C47FF?style=for-the-badge&logo=clerk&logoColor=white" alt="Clerk" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Human--in--the--Loop-Enabled-0F766E?style=flat-square" alt="Human in the Loop" />
  <img src="https://img.shields.io/badge/Multi--Tenant-Architecture-312E81?style=flat-square" alt="Multi Tenant" />
  <img src="https://img.shields.io/badge/RAG-Knowledge_Ingestion-0369A1?style=flat-square" alt="RAG" />
  <img src="https://img.shields.io/badge/Monorepo-Turborepo-EF4444?style=flat-square&logo=turborepo&logoColor=white" alt="Turborepo" />
</p>

<p align="center">
  <strong>Built for real handoffs - not just AI answers.</strong><br/>
  Escalyn AI is a multi-tenant support platform where an AI agent can answer customers, take workflow actions, escalate to a human, and preserve the same conversation state all the way through resolution.
</p>

<p align="center">
  <a href="#-why-escalyn-ai">Why it matters</a> •
  <a href="#-what-it-does">Features</a> •
  <a href="#-architecture">Architecture</a> •
  <a href="#-engineering-highlights">Engineering</a> •
  <a href="#-run-locally">Run locally</a> •
  <a href="#-roadmap">Roadmap</a>
</p>

---

## ✨ Why Escalyn AI

Most AI support demos optimize for one thing: **making the model answer**.

Real support systems have a harder job.

They need to know when the AI should continue, when it should stop, when a human should take over, how to preserve context during that handoff, and how to keep customer data isolated across organizations.

**Escalyn AI is built around that full lifecycle.**

```text
Customer → AI Agent → Tool Decision → Human Handoff → Resolution
              │              │
              ├─ keep helping
              ├─ escalate
              └─ resolve
```

> **The core idea:** the LLM is not only generating text. It participates in a controlled support workflow with explicit actions and a deterministic source of truth.

---

## ⚡ 30-second overview

| Capability | What Escalyn does |
|---|---|
| 🤖 **Agentic support** | AI responds to unresolved customer conversations using an explicit tool-enabled agent runtime. |
| 🧭 **Workflow actions** | The agent can transition real backend state through **escalate** and **resolve** tools. |
| 🧑‍💻 **Human takeover** | Escalated conversations stop receiving autonomous AI replies and become actionable in the operator dashboard. |
| 🏢 **Multi-tenant SaaS** | Clerk Organizations + organization-scoped Convex access isolate customer conversations and knowledge. |
| 📚 **Knowledge ingestion** | Documents are extracted, embedded, deduplicated, and indexed into organization-specific RAG namespaces. |
| ✨ **Operator copilot** | Human operators can enhance draft responses with AI while keeping final-send control. |
| ⚡ **Realtime state** | Customer widget and operator dashboard share reactive conversation state through Convex. |
| 🔐 **Session controls** | Customer conversations are tied to expiring contact sessions instead of trusting arbitrary IDs. |

---

## 🧩 What it does

### Customer-facing support widget

- Creates or restores a **24-hour contact session**
- Captures contact details and useful client metadata
- Starts new support conversations
- Receives AI responses while a conversation is unresolved
- Shows previous conversations in an inbox
- Continues the same thread after human escalation
- Stops accepting messages after resolution

### Operator dashboard

- Authenticated organization workspaces through Clerk
- Conversation inbox separated into **Unresolved / Escalated / Resolved**
- Full conversation thread and customer/session context
- Manual human replies on escalated conversations
- AI-assisted **Enhance** action for draft responses
- Manual conversation state changes
- Organization-scoped knowledge-base document management

### Agent behavior

The support agent has a deliberately small action surface:

- **Escalate** when a user explicitly asks for a human or signals frustration
- **Resolve** when the issue is clearly complete
- **Continue supporting** when neither action is needed

That separation keeps the agent useful without giving it uncontrolled access to arbitrary application behavior.

---

## 🔄 AI → Human workflow

```mermaid
stateDiagram-v2
    [*] --> Unresolved
    Unresolved --> Unresolved: AI continues support
    Unresolved --> Escalated: human requested / frustration detected
    Unresolved --> Resolved: issue complete
    Escalated --> Resolved: operator closes issue
    Resolved --> Unresolved: operator reopens if needed
```

### Why tool calls instead of text-only decisions?

If the model merely *says* “I escalated this,” the application still has to guess what happened.

Escalyn uses explicit tools that mutate the real conversation record. The UI then reads the resulting state from the backend, making escalation and resolution deterministic, observable, and reusable across both applications.

---

## 🏗️ Architecture

```mermaid
flowchart LR
    C[Customer] --> W[Support Widget\nNext.js + React]
    O[Support Operator] --> D[Operator Dashboard\nNext.js + Clerk]

    W --> CX[(Convex)]
    D --> CX

    CX --> A[Support Agent\nOpenAI + Convex Agent]
    A --> E[Escalate Tool]
    A --> R[Resolve Tool]

    E --> CX
    R --> CX

    D --> K[Knowledge Upload]
    K --> X[Text Extraction]
    X --> EMB[OpenAI Embeddings]
    EMB --> KB[(Org-scoped RAG Index)]

    CX --> S[(Convex Storage)]
```

### Monorepo

```text
Escalyn-AI/
├── apps/
│   ├── web/                 # Authenticated operator dashboard
│   └── widget/              # Customer-facing support widget
│
├── packages/
│   ├── backend/             # Convex schema, agents, actions, tools, RAG
│   ├── ui/                  # Shared UI + AI conversation components
│   ├── eslint-config/
│   └── typescript-config/
│
├── turbo.json
├── pnpm-workspace.yaml
└── package.json
```

---

## 🧠 Knowledge layer

Escalyn has an organization-scoped document ingestion pipeline:

```text
Upload → Store → Extract text → Hash/dedupe → Embed → Index per organization
```

The current repository implements the **ingestion and indexing** side using OpenAI embeddings and Convex RAG.

> **Current boundary:** retrieval from the knowledge index is not yet injected into every support-agent response. Grounded response generation with citations is intentionally listed in the roadmap rather than presented as finished functionality.

That distinction is deliberate: this README documents what the code actually does today.

---

## 🛠️ Engineering highlights

### Agentic systems

- Explicit tool-driven escalation and resolution
- Shared state between autonomous AI and human operators
- Human-in-the-loop escape hatch instead of unlimited agent autonomy
- Machine-readable workflow state rather than text-only decisions

### Backend & data

- Reactive Convex backend shared across two Next.js applications
- Organization-aware authorization checks
- Organization-scoped RAG namespaces
- Content hashing to avoid duplicate knowledge ingestion
- Expiring contact sessions for customer-side access

### Product engineering

- Separate customer and operator experiences over the same support lifecycle
- AI-assisted drafting for operators without removing human control
- Shared component packages in a Turborepo/pnpm monorepo
- TypeScript, validation, reusable configuration, and production-oriented observability scaffolding

---

## 🧰 Tech stack

| Layer | Technology |
|---|---|
| **Frontend** | Next.js 15, React 19, TypeScript |
| **UI** | Tailwind CSS, Radix UI / shadcn-style components |
| **Monorepo** | Turborepo, pnpm workspaces |
| **Backend / realtime data** | Convex |
| **Authentication** | Clerk + Clerk Organizations |
| **Agent runtime** | `@convex-dev/agent` |
| **LLM** | OpenAI via Vercel AI SDK |
| **Embeddings** | OpenAI `text-embedding-3-small` |
| **Knowledge indexing** | `@convex-dev/rag` |
| **Client state** | Jotai |
| **Validation** | Zod, React Hook Form |
| **Observability scaffold** | Sentry |
| **Voice exploration** | Vapi Web SDK |

---

## 🎯 A useful demo scenario

A recruiter or engineer can understand the core system with one flow:

1. Sign in to the operator dashboard and select an organization.
2. Open the customer widget for that organization.
3. Create a contact session and start a support conversation.
4. Ask a normal question and receive an AI response.
5. Ask to speak with a human.
6. Watch the conversation move to **Escalated**.
7. Open the same thread in the operator dashboard.
8. Draft a human reply and optionally use **Enhance**.
9. Send the response and mark the conversation **Resolved**.
10. Confirm that the resolved customer thread no longer accepts new messages.

**That is the heart of Escalyn:** AI autonomy with a deliberate, stateful path back to human judgment.

---

## ✅ Current implementation

<table>
<tr>
<td valign="top" width="50%">

### Shipped in the repository

- ✅ Customer contact sessions with expiration
- ✅ Organization validation
- ✅ AI-generated support responses
- ✅ Tool-driven escalation
- ✅ Tool-driven resolution
- ✅ Human operator takeover
- ✅ Conversation status management
- ✅ Customer conversation inbox
- ✅ Operator dashboard
- ✅ AI response enhancement
- ✅ Knowledge-base ingestion
- ✅ PDF/text extraction pipeline
- ✅ Embedding + vector indexing
- ✅ Duplicate-content detection
- ✅ Clerk organization isolation

</td>
<td valign="top" width="50%">

### Next

- 🟡 Inject RAG retrieval into agent generation
- 🟡 Add source citations to grounded answers
- 🟡 Complete widget branding controls
- 🟡 Add integrations management UI
- 🟡 Productionize Vapi voice support
- 🟡 Add billing/subscription enforcement
- 🟡 Add agent quality + escalation metrics
- 🟡 Add operator assignment and SLA workflows
- 🟡 Test tool selection/state transitions automatically

</td>
</tr>
</table>

---

## 📊 How I would evaluate the agent

A useful support agent should not be judged only by whether its answers sound good.

I would track:

- **Grounded-answer rate** — how often responses are supported by available knowledge
- **Tool-call correctness** — whether escalation/resolution actions are appropriate
- **Missed escalation rate** — conversations that needed a human but stayed autonomous
- **Over-escalation rate** — conversations the AI could have safely handled
- **False resolution rate** — issues closed before the customer was actually done
- **Handoff continuity** — whether the operator receives enough context to continue seamlessly
- **Time to resolution** — end-to-end outcome, not just response latency
- **Operator intervention rate** — how often humans need to correct the system

These are the kinds of signals that turn an LLM demo into an operational product.

---

## 🚀 Run locally

<details>
<summary><strong>Expand setup instructions</strong></summary>

### Prerequisites

- Node.js 20+
- pnpm 10+
- Convex project
- Clerk application with Organizations enabled
- OpenAI API key

### 1. Install dependencies

```bash
pnpm install
```

### 2. Start the Convex backend

```bash
pnpm --filter @workspace/backend dev
```

### 3. Configure environment variables

`apps/web/.env.local`

```bash
NEXT_PUBLIC_CONVEX_URL=<your-convex-url>
NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=<your-clerk-publishable-key>
CLERK_SECRET_KEY=<your-clerk-secret-key>
```

`apps/widget/.env.local`

```bash
NEXT_PUBLIC_CONVEX_URL=<your-convex-url>
```

Convex deployment secrets:

```bash
OPENAI_API_KEY=<your-openai-api-key>
CLERK_SECRET_KEY=<your-clerk-secret-key>
CLERK_JWT_ISSUER_DOMAIN=<your-clerk-jwt-issuer-domain>
```

The Clerk/Convex auth configuration expects the Clerk JWT template/application ID used by the repository's Convex authentication setup.

### 4. Start the monorepo

```bash
pnpm dev
```

Default local apps:

```text
Operator dashboard   http://localhost:3000
Customer widget      http://localhost:3001?organizationId=<CLERK_ORG_ID>
```

</details>

---

## 🗺️ Roadmap

### Reliability
- Ground agent responses in tenant knowledge with citations
- Add eval suites for escalation/resolution tool selection
- Track latency, tool failures, handoff quality, and agent outcome metrics

### Operator experience
- Assignment, ownership, priorities, and SLA workflows
- Richer customer context and support analytics
- Configurable escalation policies

### Customer experience
- Custom widget themes and branding
- Voice support through Vapi
- More robust conversation reopening and lifecycle controls

### Platform
- Integrations management
- Subscription/billing enforcement
- Stronger automated test coverage across agent + backend state transitions

---

## 💡 What this project demonstrates

Escalyn AI sits at the intersection of **agentic AI, full-stack product engineering, and reliable human-in-the-loop systems**.

It demonstrates:

- building an LLM agent that can take controlled application actions,
- designing AI-to-human escalation as a first-class product workflow,
- sharing realtime state across separate customer/operator surfaces,
- structuring a multi-tenant SaaS backend,
- building a tenant-scoped knowledge ingestion pipeline,
- thinking about agent evaluation beyond text quality,
- and documenting unfinished boundaries instead of presenting roadmap work as complete.

---

<div align="center">

### AI should not just know how to answer.
### It should know when to act — and when to hand over.

**Escalyn AI** · Agentic Customer Support Platform

</div>
