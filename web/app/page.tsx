import type { Metadata } from "next";
import Link from "next/link";
import { Brand } from "@/components/brand";
import { Icon } from "@/components/icons";
import { Architecture, Lifecycle } from "@/components/landing/interactive";
import { ThemeControl } from "@/components/theme-control";

export const metadata: Metadata = { title: "Escalyn AI: beyond conversations, intelligent resolutions" };

const STORE = "http://127.0.0.1:3000/store"; // the demo shop is a separate origin on purpose

function Section({ id, eyebrow, title, lede, children, tint }: { id: string; eyebrow: string; title: React.ReactNode; lede?: string; children: React.ReactNode; tint?: boolean }) {
  return (
    <section id={id} aria-labelledby={`${id}-h`} className="py-16 md:py-24" style={tint ? { background: "var(--bg-sunken)" } : undefined}>
      <div className="mx-auto max-w-6xl px-5">
        <p className="eyebrow">{eyebrow}</p>
        <h2 id={`${id}-h`} className="land-h2 mt-2 max-w-3xl">{title}</h2>
        {lede && <p className="mt-3 max-w-2xl text-lg leading-relaxed" style={{ color: "var(--text-muted)" }}>{lede}</p>}
        <div className="mt-10">{children}</div>
      </div>
    </section>
  );
}

const STEPS = [
  ["Understand", "Intent and route"], ["Ground", "Cited from your knowledge"], ["Propose", "Action checked by policy"],
  ["Approve", "A person decides when it matters"], ["Verify", "Result re-read and confirmed"],
];
const TRUST = [
  ["The model proposes; it does not authorize", "It can propose. Policy code decides, and money moves only after the customer's confirmation and, above the limit, a manager's approval."],
  ["A spoken “yes” confirms nothing", "Voice fills the message box. Confirm is a tap on an authenticated, hash-bound action card."],
  ["Account data is not read aloud", "The server is built to refuse speaking order details, codes, emails and card-like numbers, whatever the widget shows."],
  ["Crawled pages stay internal", "Website content is reviewed by an admin, and publication is bound to the exact text that was reviewed."],
  ["Internal notes stay off the customer channel", "Staff notes and copilot drafts live on a separate audience, enforced by database row-level security."],
  ["Tenants cannot see each other", "Every query runs under row-level security; cross-tenant access has dedicated tests."],
];
const BENCH: [string, string, string, number, number][] = [
  ["Model calls", "23", "11", 100, 47.8], ["Tokens (in + out)", "15,079", "7,645", 100, 50.7], ["Median turn latency", "2,097 ms", "666 ms", 100, 31.8],
];

export default function Landing() {
  return (
    <div style={{ background: "var(--bg)", color: "var(--text)" }}>
      <a href="#main" className="skip-link">Skip to content</a>
      <header className="sticky top-0 z-30 border-b backdrop-blur" style={{ borderColor: "var(--line)", background: "color-mix(in srgb, var(--bg) 88%, transparent)" }}>
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 px-5 py-3">
          <Link href="/" aria-label="Escalyn home"><Brand /></Link>
          <nav aria-label="Sections" className="hidden flex-1 gap-5 text-sm font-medium md:flex">
            <a href="#lifecycle">Lifecycle</a><a href="#agents">Agents</a><a href="#trust">Trust</a><a href="#evidence">Evidence</a><a href="#system">System</a>
          </nav>
          <div className="ml-auto flex items-center gap-3">
            <div className="hidden sm:block"><ThemeControl /></div>
            <Link href="/login" className="btn-secondary">Sign in</Link>
            <Link href="/overview" className="btn">Open dashboard</Link>
          </div>
        </div>
      </header>

      <main id="main">
        <section className="mx-auto grid max-w-6xl items-center gap-12 px-5 py-16 md:py-24 lg:grid-cols-[1.15fr_1fr]">
          <div>
            <p className="eyebrow">Agentic customer resolution · local sandbox build</p>
            <h1 className="mt-3 text-5xl leading-[1.04] md:text-7xl" style={{ fontFamily: "var(--font-display)", fontWeight: 500, letterSpacing: "-.02em", fontSize: "clamp(2.7rem, 6.2vw, 4.6rem)", lineHeight: 1.04 }}>
              Beyond conversations. <em style={{ color: "var(--accent)" }}>Intelligent</em> resolutions.
            </h1>
            <p className="mt-6 max-w-xl text-lg leading-relaxed" style={{ color: "var(--text-muted)" }}>
              Understand intent. Retrieve trusted knowledge. Take authorized action. Keep humans in control. Escalyn is built to resolve what customers
              actually came for, and records its work at every step.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <a className="btn !px-5 !py-3" href={STORE} target="_blank" rel="noopener noreferrer">Explore the sandbox store</a>
              <Link className="btn-secondary !px-5 !py-3" href="/traces">See an agent run</Link>
              <a className="btn-secondary !px-5 !py-3" href="#evidence">Evaluation evidence</a>
            </div>
            <p className="mt-4 text-sm" style={{ color: "var(--text-muted)" }}>The dashboard and the agent map need a sign-in (development accounts, no password). The store opens in a new tab.</p>
          </div>
          <div className="rounded-3xl border p-6" style={{ borderColor: "var(--line)", background: "var(--surface)", boxShadow: "var(--shadow-2)" }}>
            <p className="text-[11px] font-bold uppercase tracking-wider" style={{ color: "var(--amber-text)" }}>Illustrative resolution thread</p>
            <p className="font-display mt-2 text-xl">“My standing desk arrived damaged. Can you refund it?”</p>
            <ol className="relative mt-6 space-y-5" aria-label="How a request is resolved">
              <span aria-hidden="true" className="thread-line absolute bottom-3 left-[11px] top-3 w-px" style={{ background: "var(--accent-line)", animationDelay: ".2s" }} />
              {STEPS.map(([t, d], i) => (
                <li key={t} className="thread-step relative flex gap-4" style={{ animationDelay: `${0.5 + i * 0.9}s` }}>
                  <span aria-hidden="true" className="z-10 grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] font-bold"
                    style={i === STEPS.length - 1 ? { background: "var(--jade)", color: "var(--bg)" } : { background: "var(--surface)", border: "1.5px solid var(--accent)", color: "var(--accent)" }}>{i === STEPS.length - 1 ? "✓" : i + 1}</span>
                  <span className="text-sm"><strong>{t}</strong><span style={{ color: "var(--text-muted)" }}> · {d}</span></span>
                </li>
              ))}
            </ol>
            <p className="mt-6 text-xs" style={{ color: "var(--text-muted)" }}>An example, not a recorded run. Real runs are on the Agent Intelligence Map.</p>
          </div>
        </section>

        <Section id="lifecycle" eyebrow="One request, followed all the way" tint
          title={<>A resolution is a chain of checks, <em style={{ color: "var(--accent)" }}>not a single reply.</em></>}
          lede="Pick a stage to see what Escalyn does there, and what it records."><Lifecycle /></Section>

        <Section id="agents" eyebrow="Architecture" title={<>Specialists that route, <em style={{ color: "var(--accent)" }}>and checks that don&apos;t trust the model.</em></>}
          lede="A supervisor chooses which specialists run. Deterministic code, not a model, decides what is allowed.">
          <Architecture />
          <div className="mt-6 flex gap-3 rounded-xl border p-4 text-sm" style={{ borderColor: "var(--amber-line)", background: "var(--amber-soft)", color: "var(--amber-text)" }}>
            <Icon name="alert" className="mt-0.5 h-4 w-4" />
            <p><strong>Honest note.</strong> In our small real-model benchmark (8 cases, 1 repeat), a single-agent baseline passed the same 8 of 8 as the multi-agent design, with fewer
              model calls and lower latency. The multi-agent design adds a separate verifier and a completeness retry; this benchmark is too small to say whether that is worth it.</p>
          </div>
          <p className="mt-4"><Link className="font-semibold underline" style={{ color: "var(--accent)" }} href="/traces">Open the Agent Intelligence Map</Link> to see real recorded runs (sign-in needed).</p>
        </Section>

        <Section id="approval" eyebrow="Human in the loop" tint title={<>Refunds above the limit wait for <em style={{ color: "var(--accent)" }}>a person.</em></>}>
          <div className="grid gap-5 md:grid-cols-4">
            {[["1 · Proposed", "The transaction agent proposes a refund. It cannot execute one."], ["2 · Customer confirms", "A tap bound to the exact order and amount."], ["3 · Manager approves", "Above the approval limit, a manager decides. Nothing is automatic."], ["4 · Executed and verified", "The result is re-read from the store system before it is reported."]].map(([h, t], i) => (
              <div key={h} className="rounded-2xl border p-5" style={{ borderColor: i === 2 ? "var(--amber-line)" : "var(--line)", background: "var(--surface)" }}>
                <h3 className="font-display text-xl">{h}</h3><p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>{t}</p>
              </div>
            ))}
          </div>
          <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>Illustrative sequence of the real workflow. All orders and payments in this build are simulated.</p>
        </Section>

        <Section id="trust" eyebrow="Trust ledger" title={<>What Escalyn is built <em style={{ color: "var(--accent)" }}>not</em> to do.</>} lede="These are enforced in the backend and covered by automated tests, not left to the model or the interface.">
          <ul className="grid gap-4 md:grid-cols-2">
            {TRUST.map(([h, t]) => (
              <li key={h} className="flex gap-3 rounded-2xl border p-5" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
                <Icon name="check" className="mt-1 h-4 w-4" /><div><h3 className="font-semibold">{h}</h3><p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>{t}</p></div>
              </li>
            ))}
          </ul>
        </Section>

        <Section id="knowledge" eyebrow="Knowledge, voice and integrations" tint title={<>Cited answers, local voice, <em style={{ color: "var(--accent)" }}>scoped access.</em></>}>
          <div className="grid gap-5 md:grid-cols-3">
            <article className="rounded-2xl border p-5" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
              <Icon name="book" className="h-5 w-5" /><h3 className="font-display mt-2 text-xl">Cited retrieval</h3>
              <p className="quote mt-3 text-sm">“Acme Store accepts returns within 30 days of delivery.”</p><span className="chip mt-2">[1] Returns Policy › Return window</span>
              <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>Illustrative. Customers see the source and the quoted sentence; with no supporting passage the assistant says so.</p>
            </article>
            <article className="rounded-2xl border p-5" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
              <Icon name="globe" className="h-5 w-5" /><h3 className="font-display mt-2 text-xl">Website ingestion</h3>
              <p className="mt-2 text-sm" style={{ color: "var(--text-muted)" }}>Crawl (robots.txt, same site) → extract (hidden text removed) → index as internal → <strong>admin review of the exact text</strong> → publish. Customers can cite a page only after that.</p>
            </article>
            <article className="rounded-2xl border p-5" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
              <Icon name="mic" className="h-5 w-5" /><h3 className="font-display mt-2 text-xl">Local voice</h3>
              <p className="mt-2 text-sm" style={{ color: "var(--text-muted)" }}>Push-to-talk with on-device models, off by default per tenant. Audio isn&apos;t stored, the text is yours to edit before anything is sent, and voice never confirms an action.</p>
            </article>
            <article className="rounded-2xl border p-5 md:col-span-3" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
              <Icon name="key" className="h-5 w-5" /><h3 className="font-display mt-2 text-xl">MCP, scoped by the backend</h3>
              <p className="mt-2 text-sm" style={{ color: "var(--text-muted)" }}>A local MCP server lets developer tools read or work conversations with revocable, scoped credentials. Prohibited operations are refused by the API, not by the client.</p>
            </article>
          </div>
        </Section>

        <Section id="evidence" eyebrow="Evidence, not adjectives" title={<>Measured in the sandbox, <em style={{ color: "var(--accent)" }}>published as measured.</em></>}
          lede="Results from this project's own test suites and one small real-model benchmark. Nothing here is a production measurement.">
          <div className="grid gap-4 md:grid-cols-3">
            {[["770", "backend tests (accepted baseline)"], ["19", "security controls, 414 tests (accepted baseline)"], ["35 + 12", "mutation checks all caught (35 in Phase 8B, 12 in Phase 8C)"]].map(([n, t]) => (
              <div key={n} className="rounded-2xl border p-5" style={{ borderColor: "var(--line)", background: "var(--surface)" }}><p className="font-display text-5xl">{n}</p><p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>{t}</p></div>
            ))}
          </div>
          <div className="mt-5 rounded-2xl border p-6" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
            <p className="chip">Recorded benchmark</p>
            <h3 className="font-display mt-3 text-2xl">Single-agent vs multi-agent, same 8 cases</h3>
            <p className="mt-2 max-w-3xl text-sm" style={{ color: "var(--text-muted)" }}>Real model (Groq gpt-oss-120b), one repeat per case, 2026-11-28. Both designs passed 8 of 8 with 0 safety violations and 0 unsafe actions. The single-agent baseline used fewer calls and tokens and was faster.
              Eight cases cannot establish general reliability, production performance or that either design is better.</p>
            <div className="mt-5 space-y-4">
              {BENCH.map(([h, m, s, mw, sw]) => (
                <div key={h}><p className="text-xs font-bold uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>{h}</p>
                  {[["Multi-agent", m, mw, "var(--accent-2)"], ["Single-agent", s, sw, "var(--text-muted)"]].map(([n, v, w, c]) => (
                    <div key={String(n)} className="mt-1 grid grid-cols-[7rem_minmax(0,1fr)_5.5rem] items-center gap-3 text-sm"><span>{n}</span>
                      <span aria-hidden="true" className="h-3 rounded" style={{ background: "var(--bg-sunken)" }}><span className="block h-3 rounded" style={{ width: `${w}%`, background: String(c) }} /></span>
                      <b className="text-right tabular-nums">{v}</b></div>
                  ))}</div>
              ))}
            </div>
            <p className="mt-4 text-sm">Source: published evaluation record 2026-11-28 (<code>eval-real-20261128T175531Z</code>). <Link className="font-semibold underline" style={{ color: "var(--accent)" }} href="/analytics">Open the AI Performance Lab</Link> (sign-in needed) for every recorded run, including the incomplete one.</p>
          </div>
        </Section>

        <Section id="system" eyebrow="System architecture" tint title="Local services, isolated by purpose." lede="Everything runs locally in containers. Nothing here is a public deployment.">
          <svg viewBox="0 0 880 300" role="img" aria-label="System architecture: customer widget and staff dashboard talk to the API, which uses Postgres, the sandbox commerce service, the model provider, an isolated speech service and an isolated crawler" className="w-full rounded-2xl border p-2" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
            {[["Customer widget", 20, 40], ["Staff dashboard", 20, 190], ["API + worker", 310, 115], ["Postgres · row-level security", 620, 20], ["Sandbox commerce", 620, 90], ["Model provider (Groq or mock)", 620, 160], ["Speech (local, isolated)", 620, 230]].map(([t, x, y]) => (
              <g key={String(t)}><rect x={Number(x)} y={Number(y)} width={String(t).startsWith("Postgres") || String(t).startsWith("Model") ? 240 : 200} height="52" rx="12" fill="var(--surface-raised)" stroke="var(--accent)" strokeWidth="1.8" />
                <text x={Number(x) + (String(t).startsWith("Postgres") || String(t).startsWith("Model") ? 120 : 100)} y={Number(y) + 31} textAnchor="middle" fontSize="13" fontWeight="650" fill="var(--text)">{t}</text></g>
            ))}
            {[[220, 66, 310, 141], [220, 216, 310, 141], [510, 141, 620, 46], [510, 141, 620, 116], [510, 141, 620, 186], [510, 141, 620, 256]].map(([a, b, c, d], i) => (
              <path key={i} d={`M ${a} ${b} C ${(a + c) / 2} ${b}, ${(a + c) / 2} ${d}, ${c} ${d}`} fill="none" stroke="var(--accent-2)" strokeWidth="2" />
            ))}
            <text x="440" y="292" textAnchor="middle" fontSize="11" fill="var(--text-faint)">Illustrative diagram. A separate egress-proxied crawler fetches website pages; MCP clients use scoped credentials against the same API.</text>
          </svg>
        </Section>

        <section className="px-5 py-20 text-center" style={{ background: "#0B0B0D", color: "#F4F4F5" }}>
          <h2 className="land-h2 mx-auto max-w-2xl">See one request resolved, <em style={{ color: "#D6B77A" }}>step by step.</em></h2>
          <p className="mx-auto mt-3 max-w-xl" style={{ color: "#A1A1AA" }}>Ask the sandbox store for a refund, watch the agents, then approve it as a manager.</p>
          <div className="mt-8 flex flex-wrap justify-center gap-3">
            <a className="rounded-md px-6 py-3 font-semibold" style={{ background: "#D6B77A", color: "#1A1408" }} href={STORE} target="_blank" rel="noopener noreferrer">Explore the sandbox store</a>
            <Link className="rounded-md border px-6 py-3 font-semibold" style={{ borderColor: "rgba(244,244,245,.4)" }} href="/overview">Open the dashboard</Link>
          </div>
        </section>
      </main>

      <footer className="border-t px-5 py-8 text-sm" style={{ borderColor: "var(--line)", color: "var(--text-muted)" }}>
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4">
          <Brand />
          <p>A local engineering portfolio project. No customers, deployments or production metrics are claimed. Orders, payments and emails are simulated.</p>
          <nav aria-label="Footer" className="flex gap-4 font-medium"><Link href="/login">Sign in</Link><a href={STORE} target="_blank" rel="noopener noreferrer">Sandbox store</a><Link href="/overview">Dashboard</Link></nav>
        </div>
      </footer>
    </div>
  );
}
