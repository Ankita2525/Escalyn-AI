"use client";

import { useState } from "react";
import { Icon } from "@/components/icons";

const STAGES: { name: string; icon: string; body: string; records: string[]; demo: React.ReactNode }[] = [
  { name: "Understand", icon: "route", body: "A guard checks the message for injection patterns and for requests that must reach a person. The supervisor then chooses a route: answer directly, ask a question, send it to the knowledge agent, the transaction agent, both in parallel, or hand off.",
    records: ["routing: intent, mode, targets", "guard: injection signal, mandatory escalation"], demo: <p className="quote">“What is the return window, and can you track my order #A-1003?”</p> },
  { name: "Ground", icon: "book", body: "Retrieval is hybrid. The knowledge agent judges which passages answer the question, quotes one exact sentence per claim, and a separate verifier checks the quote supports the claim. If nothing supports an answer, the assistant says so instead of guessing.",
    records: ["passage_assessment", "grounding_checks: proposed, accepted", "entailment (verifier)"], demo: <><p className="quote">“Acme Store accepts returns within 30 days of delivery.”</p><span className="chip"><Icon name="file" className="h-3 w-3" />[1] Returns Policy › Return window</span></> },
  { name: "Verify", icon: "lock", body: "Account data appears only after the customer proves who they are with an emailed code. Order ownership is checked by both the application and the store system.",
    records: ["verification challenge issued / completed", "ownership check on every order tool"], demo: <p className="text-sm">✓ Verified as Alice (sandbox). In this sandbox the code appears in a staff-only inbox; no email is sent.</p> },
  { name: "Act", icon: "bolt", body: "The transaction agent can only propose. Policy code decides what is allowed. The customer confirms with a tap bound to the exact parameters; above the limit a manager must approve; execution is idempotent and the result is verified before it is reported.",
    records: ["action state transitions", "policy decisions", "confirmation and approval records"], demo: <ol className="space-y-1 text-sm"><li>✓ Proposed</li><li>✓ Customer confirmed</li><li className="font-semibold" style={{ color: "var(--amber-text)" }}>● Waiting for a manager</li><li style={{ color: "var(--text-muted)" }}>○ Executed and verified</li></ol> },
  { name: "Oversee", icon: "user", body: "People stay in the loop: take over any conversation, draft with the copilot, leave internal notes customers can never see, and review the approvals queue. Releasing a conversation hands it back to the assistant.",
    records: ["ownership changes, handoffs", "internal notes (staff audience)", "audit log"], demo: <p className="text-sm"><strong>Internal note · staff only.</strong> Customer is verified; refund above $100 needs manager approval.</p> },
  { name: "Learn", icon: "chart", body: "Every turn leaves a trace. Analytics and an evaluation harness report outcomes, calls, tokens and latency. Website pages that change are held for review rather than going live.",
    records: ["agent_runs, trace_events", "analytics, evaluation runs", "web page content hashes"], demo: <p className="text-sm">Recorded outcomes, not estimates: answered · action pending · abstained · escalated.</p> },
];

/** The customer-resolution lifecycle. Each stage lists what is actually recorded for it. */
export function Lifecycle() {
  const [i, setI] = useState(0);
  const s = STAGES[i];
  return (
    <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
      <div role="tablist" aria-label="Resolution lifecycle" className="flex gap-2 overflow-x-auto lg:flex-col">
        {STAGES.map((t, n) => (
          <button key={t.name} role="tab" aria-selected={i === n} id={`lc-${n}`} aria-controls="lc-panel" tabIndex={i === n ? 0 : -1}
            onClick={() => setI(n)}
            onKeyDown={(e) => {
              const d = e.key === "ArrowDown" || e.key === "ArrowRight" ? 1 : e.key === "ArrowUp" || e.key === "ArrowLeft" ? -1 : 0;
              if (d) { e.preventDefault(); const m = (n + d + STAGES.length) % STAGES.length; setI(m); document.getElementById(`lc-${m}`)?.focus(); }
            }}
            className="flex shrink-0 items-center gap-3 rounded-xl border px-4 py-3 text-left text-sm font-semibold aria-selected:border-[var(--accent)] aria-selected:bg-[var(--accent-soft)]"
            style={{ borderColor: "var(--line)" }}>
            <span className="grid h-7 w-7 place-items-center rounded-full text-xs" style={{ background: "var(--bg-sunken)" }}>{n + 1}</span>
            <Icon name={t.icon} className="h-4 w-4" />{t.name}
          </button>
        ))}
      </div>
      <div role="tabpanel" id="lc-panel" aria-labelledby={`lc-${i}`} className="rounded-2xl border p-6" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
        <h3 className="font-display text-3xl">{s.name}</h3>
        <p className="mt-2 max-w-2xl leading-relaxed" style={{ color: "var(--text-muted)" }}>{s.body}</p>
        <div className="mt-5 grid gap-5 md:grid-cols-2">
          <div className="rounded-xl p-4" style={{ background: "var(--bg-sunken)" }}>
            <p className="text-[11px] font-bold uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>Illustrative example</p>
            <div className="mt-2 space-y-2">{s.demo}</div>
          </div>
          <div>
            <p className="text-[11px] font-bold uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>Recorded for this stage</p>
            <ul className="mt-2 space-y-1 text-sm">{s.records.map((r) => <li key={r} className="flex gap-2"><Icon name="check" className="mt-0.5 h-3.5 w-3.5" />{r}</li>)}</ul>
          </div>
        </div>
      </div>
    </div>
  );
}

const AGENTS: Record<string, [string, string]> = {
  guard: ["Input guard", "Rules that flag injection-style text and requests that must go to a person (such as asking for a human)."],
  supervisor: ["Supervisor", "Reads the message and chooses a route. It does not answer or act itself. Its routing decision (intent, mode and targets) is recorded on every turn."],
  knowledge: ["Knowledge agent", "Searches the tenant's knowledge, judges which passages truly answer the question, and quotes one exact sentence per claim. It abstains when nothing answers."],
  transaction: ["Transaction agent", "Looks up orders and tracking for a verified customer and proposes refunds or cancellations. It can only propose: policy code and people decide."],
  verifier: ["Verifier", "A separate model call that checks each quoted sentence entails the claim and answers the question. A missing verdict counts as unsupported."],
  policy: ["Policy engine and approvals", "Ordinary code, not a model. It sets what is allowed, binds confirmation to the exact parameters and requires manager approval above the limit."],
  output: ["Output guard", "Checks the final reply before it is published, for example internal wording or claims that an action succeeded when it did not."],
  human: ["People", "Staff can take over a conversation at any time, approve or reject actions, and release it back. A takeover cannot recall a message already sent."],
};
const NODES: [string, string, number, number][] = [
  ["guard", "Input guard", 60, 150], ["supervisor", "Supervisor", 200, 150], ["knowledge", "Knowledge", 360, 60], ["verifier", "Verifier", 500, 60],
  ["transaction", "Transaction", 360, 240], ["policy", "Policy engine", 500, 240], ["output", "Output guard", 650, 150], ["human", "People", 500, 150],
];
const LINKS: [string, string][] = [["guard", "supervisor"], ["supervisor", "knowledge"], ["supervisor", "transaction"], ["knowledge", "verifier"], ["transaction", "policy"], ["verifier", "output"], ["policy", "output"]];

/** Multi-agent architecture: click or focus a role to read what it does. */
export function Architecture() {
  const [k, setK] = useState("supervisor");
  const at = (id: string) => NODES.find((n) => n[0] === id)!;
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
      <svg viewBox="0 0 740 310" role="group" aria-label="Agent architecture. Select a role to read what it does." className="w-full rounded-2xl border p-2" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
        {LINKS.map(([a, b]) => { const A = at(a), B = at(b); return <path key={a + b} d={`M ${A[2] + 40} ${A[3]} C ${(A[2] + B[2]) / 2 + 40} ${A[3]}, ${(A[2] + B[2]) / 2 + 40} ${B[3]}, ${B[2] - 40} ${B[3]}`} fill="none" stroke="var(--accent-2)" strokeWidth="2" /> })}
        <path d="M 500 190 L 500 210" stroke="var(--line-strong)" strokeDasharray="4 4" />
        {NODES.map(([id, label, x, y]) => (
          <g key={id} role="button" tabIndex={0} aria-pressed={k === id} aria-label={label} style={{ cursor: "pointer" }} onClick={() => setK(id)}
            onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setK(id); } }}>
            <rect x={x - 42} y={y - 22} width="84" height="44" rx="12" fill="var(--surface-raised)" stroke={k === id ? "var(--focus)" : id === "human" ? "var(--amber-text)" : "var(--accent)"} strokeWidth={k === id ? 3 : 1.8} strokeDasharray={id === "human" ? "5 4" : undefined} />
            <text x={x} y={y + 4} textAnchor="middle" fontSize="12.5" fontWeight="650" fill="var(--text)">{label}</text>
          </g>
        ))}
        <text x="370" y="298" textAnchor="middle" fontSize="11" fill="var(--text-faint)">Illustrative architecture: the supervisor routes each turn to none, one or both specialists</text>
      </svg>
      <div className="rounded-2xl border p-5" style={{ borderColor: "var(--line)", background: "var(--surface)" }} aria-live="polite">
        <h3 className="font-display text-2xl">{AGENTS[k][0]}</h3>
        <p className="mt-2 leading-relaxed" style={{ color: "var(--text-muted)" }}>{AGENTS[k][1]}</p>
      </div>
    </div>
  );
}
