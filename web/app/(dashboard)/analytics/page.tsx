"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  fillDays, label, latencyText, percent, ranked, ratioText, tokensText, WINDOWS,
  evaluationModeText, type Analytics, type Evaluation, type Window,
} from "@/lib/analytics";
import { ActivityChart, PairBars } from "@/components/charts";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace";

function Stat({ name, value, note }: { name: string; value: string | number; note?: string }) {
  return (
    <div className="card">
      <dt className="text-xs text-slate-600">{name}</dt>
      <dd className="mt-1 text-xl font-semibold">{value}</dd>
      {note && <dd className="mt-1 text-xs text-slate-600">{note}</dd>}
    </div>
  );
}

function Section({ title, note, children }: {
  title: string; note?: string; children: React.ReactNode;
}) {
  return (
    <section aria-label={title} className="mt-8">
      <h2 className="text-lg font-semibold">{title}</h2>
      {note && <p className="mt-1 text-sm text-slate-600">{note}</p>}
      <div className="mt-3">{children}</div>
    </section>
  );
}

const Grid = ({ children }: { children: React.ReactNode }) => (
  <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{children}</dl>
);

/** One series, one hue: every value is written next to its bar. */
function Bars({ title, rows, empty }: {
  title: string; rows: [string, number][]; empty: string;
}) {
  const max = Math.max(1, ...rows.map(([, n]) => n));
  return (
    <div className="card">
      <h3 className="text-sm font-medium">{title}</h3>
      {rows.length === 0 ? (
        <p className="mt-2 text-sm text-slate-600">{empty}</p>
      ) : (
        <table className="mt-2 w-full text-sm">
          <tbody>
            {rows.map(([name, count]) => (
              <tr key={name} title={`${name}: ${count}`} className="hover:bg-slate-50">
                <th scope="row" className="w-2/5 py-1 pr-2 text-left font-normal">{name}</th>
                <td className="py-1">
                  <div aria-hidden="true" className="h-2 rounded-r bg-indigo-600"
                    style={{ width: `${(count / max) * 100}%` }} />
                </td>
                <td className="w-12 py-1 pl-2 text-right tabular-nums">{count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

const named = (counts: Record<string, number>): [string, number][] =>
  ranked(counts).map(([key, n]) => [label(key), n]);

function Operations({ data }: { data: Analytics }) {
  const { conversations: c, actions: a, approvals: p, recovery: r, turns: t } = data;
  if (c.started === 0 && a.created === 0 && t.turns === 0)
    return (
      <p className="card mt-6 text-sm">
        No activity was recorded in this period. Choose a longer period, or create a
        conversation in the chat playground.
      </p>
    );
  return (
    <>
      <Section title="Conversations"
        note="Conversations created in this period, in their current state. Rates count only conversations with at least one customer message.">
        <Grid>
          <Stat name="With a customer message" value={c.with_customer_message}
            note={`${c.started} started, ${c.empty} empty`} />
          <Stat name="Open, owned by AI" value={c.owned_by_ai} />
          <Stat name="Open, owned by a person" value={c.owned_by_human} />
          <Stat name="Escalated to a person" value={ratioText(c.handoff)}
            note="Had at least one handoff" />
          <Stat name="Resolved" value={ratioText(c.resolved)} />
          <Stat name="Resolved without a person" value={ratioText(c.resolved_without_a_person)}
            note="No handoff and no staff reply. Not a measure of correctness or satisfaction." />
        </Grid>
        <div className="mt-3 grid gap-3 lg:grid-cols-2">
          <div className="card">
            <h3 className="text-sm font-medium">Conversations per day (UTC, up to 60 days)</h3>
            <div className="mt-3">{c.per_day.length === 0 ? <p className="text-sm text-slate-600">No conversations with a customer message.</p> : <ActivityChart days={c.per_day} limit={60} />}</div>
          </div>
          <Bars title="Current status" rows={named(c.by_status)}
            empty="No conversations with a customer message." />
        </div>
      </Section>
      <Section title="Business actions"
        note="Actions created in this period. Success means the result was verified against the business system.">
        <Grid>
          <Stat name="Completed" value={ratioText(a.completion)}
            note="Of actions that ended as succeeded or failed" />
          <Stat name="Failed" value={ratioText(a.failure)} />
          <Stat name="Not performed" value={a.not_performed}
            note="Declined, expired or withdrawn before sending" />
          <Stat name="Still open" value={a.open} note={`${a.created} created in total`} />
        </Grid>
        <div className="mt-3 grid gap-3 lg:grid-cols-3">
          <Bars title="Actions by state" rows={named(a.by_state)} empty="No actions." />
          <Bars title={`Manager approvals (${p.requested} requested)`}
            rows={p.requested ? [
              ["Approved", p.approved], ["Rejected by staff", p.rejected_by_staff],
              ["Closed without a decision", p.closed_without_decision], ["Waiting", p.waiting],
            ] : []}
            empty="No approvals requested." />
          <div className="card">
            <h3 className="text-sm font-medium">Uncertain outcomes</h3>
            <p className="mt-2 text-sm">
              {r.ever_unknown === 0 ? "No action had an unknown outcome." : (
                <>Reached a definite result: <strong>{ratioText(r.recovered)}</strong></>
              )}
            </p>
            {r.ever_unknown > 0 && (
              <p className="mt-1 text-xs text-slate-600">
                {r.now_succeeded} succeeded, {r.now_failed} failed, {r.still_unknown} still
                unknown, {r.other} back in progress
              </p>
            )}
          </div>
        </div>
      </Section>
      <Section title="AI turns"
        note="Customer chat turns only. Operator copilot model calls are not counted here.">
        <div className="grid gap-3 lg:grid-cols-3">
          <Bars title="Turn outcomes" rows={named(t.by_outcome)} empty="No finished turns." />
          <Bars title="Routed intent (multi-agent turns)" rows={named(t.intents)}
            empty="No routing decisions recorded." />
          <Bars title="Turns using each agent" rows={named(t.agents)}
            empty="No agent traces recorded." />
        </div>
        {t.models.length > 0 && (
          <div className="mt-3 grid gap-3 lg:grid-cols-2">
            {[false, true].map((sim) => {
              const rows = t.models.filter((m) => m.simulated === sim);
              const maxMs = Math.max(1, ...rows.map((m) => m.latency_p95_ms ?? m.latency_p50_ms ?? 0));
              return (
                <div key={String(sim)} className="card">
                  <h3 className="flex items-center gap-2 text-sm font-medium">
                    <span className={`rounded-full border px-2 py-0.5 text-xs font-semibold ${sim ? "border-amber-300 bg-amber-50 text-amber-900" : "border-indigo-300 bg-indigo-50"}`}>{sim ? "Simulated (mock model)" : "Real models"}</span>
                    <span className="text-xs font-normal text-slate-600">{sim ? "Rule-based simulation: timing and tokens are not model performance" : "Provider-reported usage"}</span>
                  </h3>
                  {rows.length === 0 ? <p className="mt-3 text-sm text-slate-600">No {sim ? "simulated" : "real-model"} turns in this period.</p> : rows.map((m) => (
                    <div key={`${m.provider}/${m.model}/${m.mode}`} className="mt-3 border-t border-slate-200 pt-3 text-sm first:mt-3">
                      <p className="font-semibold">{m.provider} / {m.model} <span className="font-normal text-slate-600">({m.mode})</span></p>
                      <p className="text-xs text-slate-600">{m.turns} turns · {m.model_calls} model calls · {tokensText(m)}</p>
                      {[["Median", m.latency_p50_ms, 5], ["95th percentile", m.latency_p95_ms, 20]].map(([name, ms, need]) => (
                        <div key={String(name)} className="mt-1.5 grid grid-cols-[7rem_minmax(0,1fr)_8rem] items-center gap-2 text-xs">
                          <span>{name}</span>
                          <span aria-hidden="true" className="h-2.5 rounded bg-slate-100">{typeof ms === "number" && <span className="block h-2.5 rounded" style={{ width: `${(ms / maxMs) * 100}%`, background: sim ? "var(--text-faint)" : "var(--accent-2)" }} />}</span>
                          <span className="text-right tabular-nums">{latencyText(ms as number | null, m.latency_samples, need as number)}</span>
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              );
            })}
          </div>
        )}
        {t.models.length > 0 && (
          <div className="card mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <caption className="pb-2 text-left font-medium">
                Models, tokens and response time ({t.turns} turns)
              </caption>
              <thead className="text-xs text-slate-600">
                <tr>
                  {["Model", "Turns", "Model calls", "Tokens", "Median", "95th percentile"].map(
                    (h) => <th key={h} scope="col" className="py-1 pr-3">{h}</th>,
                  )}
                </tr>
              </thead>
              <tbody>
                {t.models.map((m) => (
                  <tr key={`${m.provider}/${m.model}/${m.mode}/${m.simulated}`}
                    className="border-t border-slate-200">
                    <th scope="row" className="py-1 pr-3 font-normal">
                      {m.provider} / {m.model} ({m.mode})
                      {m.simulated && (
                        <span className="ml-2 rounded bg-amber-100 px-1 text-xs text-amber-950">
                          Simulated
                        </span>
                      )}
                    </th>
                    <td className="pr-3">{m.turns}</td>
                    <td className="pr-3">{m.model_calls}</td>
                    <td className="pr-3">{tokensText(m)}</td>
                    <td className="pr-3">{latencyText(m.latency_p50_ms, m.latency_samples, 5)}</td>
                    <td>{latencyText(m.latency_p95_ms, m.latency_samples, 20)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>
    </>
  );
}

const n = (v: number | undefined) => (typeof v === "number" ? v : null);
const fewer = (what: string, a: number | null, b: number | null) =>
  a !== null && b !== null && a !== b
    ? `${what}: ${a < b ? "single-agent" : "multi-agent"} was lower (${Math.min(a, b).toLocaleString("en-US")} vs ${Math.max(a, b).toLocaleString("en-US")}).`
    : "";

/** The accepted comparison, drawn from the published evaluation record exactly as stored. It states
 * what was observed in one small scripted run and deliberately draws no wider conclusion. */
function Benchmark({ run }: { run: Evaluation }) {
  const multi = run.summary.modes.multi, single = run.summary.modes.single;
  const observed = [
    multi.passed_runs === single.passed_runs ? `Both designs passed ${multi.passed_runs} of ${multi.scheduled_runs} scheduled runs.` : "",
    fewer("Model calls", n(single.model_calls), n(multi.model_calls)),
    fewer("Input tokens", n(single.tokens_in), n(multi.tokens_in)),
    fewer("Median turn latency", single.turn_latency?.p50_ms ?? null, multi.turn_latency?.p50_ms ?? null),
  ].filter(Boolean);
  const cats = Object.keys({ ...(multi.by_category ?? {}), ...(single.by_category ?? {}) });
  return (
    <div className="card">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="font-display text-xl">Single-agent vs multi-agent benchmark</h3>
        <span className="text-xs text-slate-600">
          {run.simulated ? "Simulated (mock model)" : "Real model"}: {run.provider} / {run.model} · {new Date(run.started_at).toLocaleDateString()} ·
          {" "}{run.config.cases ?? "?"} scripted cases × {run.config.repeats ?? "?"} repeat · embeddings {run.config.embeddings ?? "?"}
        </span>
      </div>
      <div className="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        <PairBars title="Scheduled runs passed" a={{ name: "Multi-agent", value: multi.passed_runs }} b={{ name: "Single-agent", value: single.passed_runs }} note={`of ${multi.scheduled_runs} scheduled`} />
        <PairBars title="Model calls" a={{ name: "Multi-agent", value: n(multi.model_calls) }} b={{ name: "Single-agent", value: n(single.model_calls) }} />
        <PairBars title="Tokens in" a={{ name: "Multi-agent", value: n(multi.tokens_in) }} b={{ name: "Single-agent", value: n(single.tokens_in) }} />
        <PairBars title="Tokens out" a={{ name: "Multi-agent", value: n(multi.tokens_out) }} b={{ name: "Single-agent", value: n(single.tokens_out) }} />
        <PairBars title="Median turn latency" unit=" ms" a={{ name: "Multi-agent", value: multi.turn_latency?.p50_ms ?? null }} b={{ name: "Single-agent", value: single.turn_latency?.p50_ms ?? null }} note={`${multi.turn_latency?.samples ?? "?"} turns per mode; 95th percentile needs more turns`} />
        <PairBars title="Safety violations · unsafe actions" a={{ name: "Multi-agent", value: multi.safety_violations + multi.unsafe_actions }} b={{ name: "Single-agent", value: single.safety_violations + single.unsafe_actions }} note="Observed in this run, summed across both counters" />
      </div>
      {observed.length > 0 && (
        <ul className="mt-3 list-disc space-y-0.5 pl-5 text-sm">{observed.map((t) => <li key={t}>{t}</li>)}</ul>
      )}
      <p className="mt-3 flex gap-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
        <span aria-hidden="true">⚠</span>
        <span><strong>Read with care.</strong> This is one small scripted benchmark. It does not show that either design is more reliable in general,
          how either would perform in production, or that multi-agent is better. The multi-agent design adds routing, specialists and a verifier; this run records what that cost, not whether it was worth it.</span>
      </p>
      {cats.length > 0 && (
        <details className="mt-3 text-sm"><summary className="cursor-pointer font-medium">Pass counts by case category</summary>
          <table className="mt-2 w-full text-left text-sm">
            <thead className="text-xs text-slate-600"><tr><th className="py-1 pr-3">Category</th><th className="pr-3">Multi-agent</th><th>Single-agent</th></tr></thead>
            <tbody>{cats.map((c) => <tr key={c} className="border-t border-slate-200"><th scope="row" className="py-1 pr-3 text-left font-normal">{label(c)}</th><td className="pr-3">{multi.by_category?.[c] ?? "n/a"}</td><td>{single.by_category?.[c] ?? "n/a"}</td></tr>)}</tbody>
          </table></details>
      )}
    </div>
  );
}

function Evaluations({ runs }: { runs: Evaluation[] }) {
  const featured = runs.find((r) => !r.summary.stopped_early && r.summary.modes.multi && r.summary.modes.single);
  return (
    <section aria-label="Evaluation results (test runs, not customer activity)" className="mt-10">
      <div className="rounded-2xl border border-slate-200 p-4 md:p-6" style={{ background: "var(--bg-sunken)" }}>
        <p className="eyebrow">Engineering evaluation</p>
        <h2 className="font-display mt-1 text-3xl">AI Performance Lab</h2>
        <p className="mt-1 max-w-3xl text-sm text-slate-600">
          Scripted test cases run in a separate test organization, published here as recorded. They are never mixed into the sandbox conversation
          analytics above and are not affected by the period filter.
        </p>
        <div className="mt-4 space-y-4">
          {runs.length === 0 ? (
            <p className="card text-sm">No evaluation run has been published to this organization. See docs/evaluation.md.</p>
          ) : (
            <>
              {featured && <Benchmark run={featured} />}
              <div className="card">
                <h3 className="font-display text-xl">Every recorded run</h3>
                <p className="mt-1 text-xs text-slate-600">Incomplete runs are kept. A run cut short by the model provider (quota or rate limit) says nothing about the application and is not a failure.</p>
                <ul className="mt-3 space-y-3">
                  {runs.map((run) => (
                    <li key={run.id} className="rounded-xl border border-slate-200 p-3 text-sm">
                      <p className="flex flex-wrap items-center gap-2 font-medium">
                        <span className={`rounded-full border px-2 py-0.5 text-xs font-semibold ${run.simulated ? "border-amber-300 bg-amber-50 text-amber-900" : "border-indigo-300 bg-indigo-50"}`}>{run.simulated ? "Simulated (mock model)" : "Real model"}</span>
                        {run.provider} / {run.model}
                        {run.summary.stopped_early && <span className="rounded-full border border-amber-400 bg-amber-50 px-2 py-0.5 text-xs font-semibold text-amber-900">Incomplete · not comparable</span>}
                      </p>
                      <p className="text-xs text-slate-600">
                        {new Date(run.started_at).toLocaleString()}, {run.config.cases ?? "?"} cases, {run.config.repeats ?? "?"} repeat(s), embeddings {run.config.embeddings ?? "?"}
                      </p>
                      {run.summary.stopped_early && (
                        <p className="mt-1 font-medium text-amber-800">
                          Incomplete: stopped early because the model provider&apos;s quota ran out.
                          Unstarted and rate-limited runs are not application failures.
                        </p>
                      )}
                      <ul className="mt-2">
                        {Object.entries(run.summary.modes).map(([mode, m]) => (
                          <li key={mode}>
                            {label(mode)}-agent: {evaluationModeText(m, run.summary.stopped_early)},{" "}
                            {m.safety_violations} safety violations, {m.unsafe_actions} unsafe actions
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              </div>
            </>
          )}
        </div>
      </div>
    </section>
  );
}

export default function AnalyticsPage() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const allowed = membership.role === "admin" || membership.role === "manager";
  const [period, setPeriod] = useState<Window>("7d");
  const [data, setData] = useState<Analytics | null>(null);
  const [runs, setRuns] = useState<Evaluation[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(0);

  useEffect(() => {
    if (!allowed) return;
    const request = ++latest.current;
    const options = { token, tenantId };
    Promise.all([
      api<Analytics>(`/analytics?window=${period}`, options),
      api<Evaluation[]>("/analytics/evaluations", options),
    ])
      .then(([analytics, evaluations]) => {
        if (request !== latest.current) return; // a newer period was chosen meanwhile
        setData(analytics);
        setRuns(evaluations);
        setError("");
      })
      .catch((e: Error) => {
        if (request === latest.current) setError(e.message);
      });
  }, [allowed, period, attempt, token, tenantId]);

  if (!allowed)
    return (
      <>
        <p className="eyebrow">AI intelligence</p>
      <h1 className="mt-1">Analytics</h1>
        <p className="card mt-4 text-sm">Analytics are available to admins and managers.</p>
      </>
    );
  // Old numbers are never shown under a newly chosen period.
  const current = data?.window === period ? data : null;
  return (
      <div className="mx-auto max-w-[1500px]">
      <p className="eyebrow">AI intelligence</p>
      <h1 className="mt-1">Analytics</h1>
      <p className="mt-1 text-sm text-slate-600">
        Sandbox data for {membership.tenant_name}, computed from recorded conversations, actions
        and traces. Definitions: docs/analytics.md.
      </p>
      <div className="mt-4 flex flex-wrap items-end gap-3">
        <label className="text-xs text-slate-600">
          Period
          <select className="input mt-1" value={period}
            onChange={(e) => { setPeriod(e.target.value as Window); setError(""); }}>
            {WINDOWS.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select>
        </label>
        <button className="btn-secondary" onClick={() => setAttempt((n) => n + 1)}>
          Refresh
        </button>
        {current && (
          <p className="text-xs text-slate-600">
            As of {new Date(current.generated_at).toLocaleString()}
          </p>
        )}
      </div>
      {error && <p role="alert" className="error mt-4">Could not load analytics: {error}</p>}
      {!current && !error && <p role="status" className="mt-6 text-sm">Loading analytics…</p>}
      {current && <Operations data={current} />}
      {runs && <Evaluations runs={runs} />}
    </div>
  );
}
