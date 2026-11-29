"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  canResume, modelLabel, tokenLabel, type Run, type RunDetail,
} from "@/lib/agents";
import { AgentMap, ReplayControls } from "@/components/agent-map";
import { Icon } from "@/components/icons";
import { EmptyState, PageHeader, Panel, Pill } from "@/components/ui";
import { buildStages, MULTI_EDGES, MULTI_NODES, SINGLE_EDGES, SINGLE_NODES, STATE_WORD } from "@/lib/trace-map";
import { stateLabel, type Action, type Decision } from "@/lib/actions";
import { api } from "@/lib/api";
import { DecisionList } from "@/components/action-history";
import { useWorkspace } from "@/lib/workspace";

const GOOD = ["ok", "completed", "allowed", "published"];

export default function Traces() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [runs, setRuns] = useState<Run[]>([]);
  const [run, setRun] = useState<RunDetail | null>(null);
  const [error, setError] = useState("");
  const [business, setBusiness] = useState<{ actions: Action[]; decisions: Decision[] } | null>(
    null,
  );
  const [loaded, setLoaded] = useState(false);
  const [selected, setSelected] = useState<string | null>("supervisor");
  const [cursor, setCursor] = useState<number | null>(null);

  const fail = (e: Error) => setError(e.message);

  const open = useCallback(
    (id: string) => {
      api<RunDetail>(`/runs/${id}`, { token, tenantId })
        .then(async (detail) => {
          setBusiness(null);
          setRun(detail);
          const query = `conversation_id=${detail.conversation_id}`;
          const [actions, decisions] = await Promise.all([
            api<Action[]>(`/actions?${query}`, { token, tenantId }),
            api<Decision[]>(`/policy-decisions?${query}`, { token, tenantId }),
          ]);
          setBusiness({ actions, decisions });
        })
        .catch((e: Error) => setError(e.message));
    },
    [token, tenantId],
  );

  const list = useCallback(
    () =>
      api<Run[]>("/runs", { token, tenantId })
        .then(setRuns)
        .catch((e: Error) => setError(e.message))
        .finally(() => setLoaded(true)),
    [token, tenantId],
  );

  useEffect(() => {
    void list();
    const wanted = new URLSearchParams(window.location.search).get("run");
    if (wanted) open(wanted);
  }, [list, open]);

  async function resume(id: string) {
    setError("");
    try {
      await api(`/runs/${id}/resume`, { method: "POST", token, tenantId });
    } catch (e) {
      fail(e as Error);
    }
    open(id);
    void list();
  }

  const single = run?.mode === "single";
  const nodes = single ? SINGLE_NODES : MULTI_NODES;
  const edges = single ? SINGLE_EDGES : MULTI_EDGES;
  const map = run && run.events.length > 0 ? buildStages(run.events, nodes) : null;
  const zero = run && run.events.length ? Math.min(...run.events.map((e) => Date.parse(e.started_at))) : 0;
  const marks = run ? run.events.map((e) => Date.parse(e.started_at) - zero).filter((n) => Number.isFinite(n)) : [];
  const chosen = map && selected && map.stages[selected] ? selected : null;
  const stage = chosen && map ? map.stages[chosen] : null;
  const node = chosen ? nodes.find((n) => n.id === chosen) : null;

  return (
    <div className="mx-auto max-w-[1500px]">
      <PageHeader eyebrow="AI intelligence" title="Agent Intelligence Map"
        actions={<button type="button" className="btn-secondary" onClick={() => void list()}>Refresh runs</button>}>
        Follow one recorded AI turn through routing, specialists, deterministic checks and publication. Everything here is read from
        recorded trace events (names, statuses, timing, counts). Prompts, document text and model reasoning are not stored in traces.
      </PageHeader>
      {error && <p role="alert" className="error mb-3">{error}</p>}
      <div className="grid gap-4 xl:grid-cols-[18rem_minmax(0,1fr)]">
        <nav aria-label="Runs" className="card max-h-[70vh] space-y-1 overflow-y-auto !p-2 text-sm xl:sticky xl:top-20">
          {loaded && runs.length === 0 && <div className="p-2"><EmptyState icon="route" title="No turns yet">Use the chat playground to record one.</EmptyState></div>}
          {runs.map((r) => (
            <button key={r.id} type="button" onClick={() => { setError(""); setCursor(null); open(r.id); }}
              aria-current={run?.id === r.id ? "true" : undefined}
              className="block w-full rounded-lg border-l-[3px] border-transparent px-2.5 py-2 text-left hover:bg-slate-100 aria-[current=true]:border-indigo-700 aria-[current=true]:bg-indigo-50">
              <span className="flex items-center justify-between gap-2">
                <span className="font-semibold">{r.outcome ?? r.status}</span>
                <Pill tone={r.simulated ? "warn" : "brand"}>{r.simulated ? "Mock" : "Real model"}</Pill>
              </span>
              <span className="block text-xs text-slate-600">{new Date(r.created_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })} · {r.mode} · {r.latency_ms ?? "?"} ms</span>
            </button>
          ))}
        </nav>

        <section aria-live="polite" className="min-w-0 space-y-4">
          {!run && <div className="card"><EmptyState icon="route" title="Select a turn">Pick a recorded turn to see which stages ran, in what order and for how long.</EmptyState></div>}
          {run && (
            <>
              <div className={`flex gap-3 rounded-xl border p-3 text-sm ${run.simulated ? "border-amber-300 bg-amber-50 text-amber-900" : "border-indigo-300 bg-indigo-50"}`}>
                <Icon name={run.simulated ? "alert" : "check"} className="mt-0.5 h-4 w-4" />
                <p>{run.simulated
                  ? <><strong>Mock-model trace.</strong> Recorded from the deterministic rule-based simulation ({run.model}), not a real model. Timing and tokens are not model performance.</>
                  : <><strong>Real-model trace.</strong> {modelLabel(run)}.</>}</p>
              </div>

              <Panel id="outcome" title="Selected turn" icon="route">
                <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm md:grid-cols-4">
                  {[["Status · outcome", `${run.status} · ${run.outcome ?? "none"}`], ["Mode", `${run.mode}${run.attempts > 1 ? ` · ${run.attempts} attempts` : ""}`],
                    ["Latency", run.latency_ms === null ? "not recorded" : `${run.latency_ms} ms`], ["Agent hops", String(run.hops)],
                    ["Model calls", String(run.llm_calls)], ["Tool calls", String(run.tool_calls)], ["Tokens", tokenLabel(run.tokens_in, run.tokens_out)],
                    ["Recorded events", String(run.events.length)]].map(([k, v]) => (
                    <div key={k}><dt className="text-xs font-bold uppercase tracking-wider text-slate-600">{k}</dt><dd className="mt-0.5 font-semibold">{v}</dd></div>
                  ))}
                </dl>
                <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
                  <Link className="font-semibold text-indigo-700 underline" href={`/inbox?c=${run.conversation_id}`}>Open the conversation</Link>
                  {business && business.actions.length > 0 && <Link className="font-semibold text-indigo-700 underline" href="/approvals">Actions in this conversation ({business.actions.length})</Link>}
                </div>
                {run.error_code && <p className="error mt-2">Interrupted: {run.error_code}</p>}
                {canResume(run) && (
                  <button className="btn mt-2" onClick={() => void resume(run.id)}>Resume from checkpoint</button>
                )}
              </Panel>

              {!map ? (
                <div className="card"><EmptyState icon="route" title="No trace events were recorded for this turn">The outcome above is all that was stored.</EmptyState></div>
              ) : (
                <>
                  <Panel id="graph" title="Execution graph" icon="branch"
                    aside={<ul className="hidden flex-wrap gap-x-3 gap-y-1 text-xs text-slate-600 sm:flex" aria-label="Legend">
                      {(["executed", "verified", "rejected", "failed", "skipped"] as const).map((k) => <li key={k}><span aria-hidden="true" className="mr-1" style={{ color: k === "executed" ? "var(--accent)" : k === "verified" ? "var(--jade)" : k === "rejected" ? "var(--amber-text)" : k === "failed" ? "var(--rose-text)" : "var(--text-faint)" }}>{k === "verified" ? "✓" : k === "rejected" ? "!" : k === "failed" ? "✕" : k === "skipped" ? "◌" : "●"}</span>{STATE_WORD[k]}</li>)}
                    </ul>}>
                    <ReplayControls totalMs={map.totalMs} marks={marks} cursor={cursor} setCursor={setCursor} />
                    <div className="mt-3"><AgentMap nodes={nodes} edges={edges} stages={map.stages} selected={chosen} onSelect={setSelected}
                      cursor={cursor} width={single ? 960 : 1120} height={single ? 400 : 530} /></div>
                    <p className="mt-2 text-xs text-slate-600">Solid champagne lines connect stages that both have recorded events. Dashed grey lines are paths that did not run, or conditional escalation paths: the record does not say which stage routed to escalation.</p>
                  </Panel>

                  <div className="grid gap-4 2xl:grid-cols-[minmax(0,1fr)_26rem]">
                    <Panel id="timeline" title="Execution timeline" icon="clock">
                      {map.totalMs === null ? <p className="text-sm text-slate-600">No timing was recorded for this turn.</p> : (
                        <ol className="space-y-1.5 text-xs">
                          {nodes.filter((n) => map.stages[n.id].state !== "skipped").sort((a, b) => (map.stages[a.id].startMs ?? 0) - (map.stages[b.id].startMs ?? 0)).map((n) => {
                            const st = map.stages[n.id];
                            const left = st.startMs === null ? 0 : (st.startMs / map.totalMs!) * 100;
                            const w = st.durationMs === null ? 0.6 : Math.max((st.durationMs / map.totalMs!) * 100, 0.6);
                            return (
                              <li key={n.id}>
                                <button type="button" onClick={() => setSelected(n.id)} aria-pressed={chosen === n.id}
                                  className="grid w-full grid-cols-[8.5rem_minmax(0,1fr)_6.5rem] items-center gap-2 rounded-md px-1 py-1 text-left hover:bg-slate-100 aria-pressed:bg-indigo-50">
                                  <span className="truncate font-semibold">{n.label}</span>
                                  <span aria-hidden="true" className="relative h-3 rounded bg-slate-100">
                                    <span className="absolute h-3 rounded" style={{ left: `${Math.min(left, 99.4)}%`, width: `${Math.min(w, 100 - left)}%`, background: st.state === "verified" ? "var(--jade)" : st.state === "failed" ? "var(--rose-text)" : st.state === "rejected" ? "var(--amber-text)" : "var(--accent-2)" }} />
                                    {cursor !== null && <span className="absolute inset-y-[-3px] w-0.5 bg-slate-900" style={{ left: `${(cursor / map.totalMs!) * 100}%` }} />}
                                  </span>
                                  <span className="text-right tabular-nums text-slate-600">{st.durationMs === null ? "no timing" : `${st.durationMs} ms`}</span>
                                </button>
                              </li>
                            );
                          })}
                        </ol>
                      )}
                      <p className="mt-3 text-xs text-slate-600">Bars start at each stage&apos;s first recorded event and end at its last, so stages that overlap ran at the same time. Total recorded span: {map.totalMs === null ? "unknown" : `${map.totalMs} ms`}.</p>
                    </Panel>

                    <Panel id="inspect" title={node ? node.label : "Node inspector"} icon="search">
                      {!node || !stage ? <p className="text-sm text-slate-600">Select a stage in the graph or timeline to see its recorded events, durations, tokens and routing details.</p> : (
                        <div className="text-sm">
                          <p className="flex items-center gap-2"><Pill tone={stage.state === "verified" ? "good" : stage.state === "failed" ? "bad" : stage.state === "rejected" ? "warn" : stage.state === "skipped" ? "neutral" : "brand"}
                            icon={stage.state === "verified" ? "check" : stage.state === "failed" ? "x" : stage.state === "rejected" ? "alert" : stage.state === "skipped" ? "clock" : "bolt"}>{STATE_WORD[stage.state]}</Pill>
                            <span className="text-slate-600">{node.sub}</span></p>
                          {stage.state === "skipped" ? <p className="mt-2 text-slate-600">No events were recorded for this stage in this turn, so it did not run. The record does not state why.</p> : (
                            <>
                              <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2">
                                <div><dt className="text-xs text-slate-600">Time span</dt><dd className="font-semibold">{stage.durationMs === null ? "not recorded" : `${stage.durationMs} ms (+${stage.startMs} to +${stage.endMs})`}</dd></div>
                                <div><dt className="text-xs text-slate-600">Runs of this stage</dt><dd className="font-semibold">{stage.runs || "n/a"}{stage.retries ? ` · ${stage.retries} retry` : ""}</dd></div>
                                <div><dt className="text-xs text-slate-600">Model calls</dt><dd className="font-semibold">{stage.llmCalls}</dd></div>
                                <div><dt className="text-xs text-slate-600">Tool calls</dt><dd className="font-semibold">{stage.toolCalls}</dd></div>
                                <div className="col-span-2"><dt className="text-xs text-slate-600">Tokens (model calls in this stage)</dt><dd className="font-semibold">{stage.llmCalls === 0 ? "no model call" : tokenLabel(stage.tokensIn, stage.tokensOut)}</dd></div>
                                {stage.llmCalls > 0 && <div className="col-span-2"><dt className="text-xs text-slate-600">Model</dt><dd className="font-semibold">{modelLabel(run)}</dd></div>}
                              </dl>
                              <h3 className="mt-4 text-xs font-bold uppercase tracking-wider text-slate-600">Recorded events</h3>
                              <ol className="mt-1.5 space-y-2">
                                {[...stage.events].sort((a, b) => Date.parse(a.started_at) - Date.parse(b.started_at) || a.id - b.id).map((e) => (
                                  <li key={e.id} className="rounded-lg border border-slate-200 p-2 text-xs">
                                    <p className="flex flex-wrap items-center justify-between gap-1"><span><strong>{e.name}</strong> · {e.kind}</span>
                                      <Pill tone={GOOD.includes(e.status) ? "good" : e.status === "retrying" || e.status === "rate_limited" ? "warn" : "neutral"}>{e.status}</Pill></p>
                                    <p className="text-slate-600">+{Date.parse(e.started_at) - zero} ms · took {e.duration_ms} ms{e.kind === "llm" && ` · tokens ${tokenLabel(e.tokens_in, e.tokens_out)}`}</p>
                                    {Object.keys(e.attrs).length > 0 && (
                                      <details className="mt-1 text-slate-600"><summary className="cursor-pointer">{e.name === "routing" ? "routing decision" : "recorded details"}</summary>
                                        <pre className="mt-1 overflow-x-auto whitespace-pre-wrap">{JSON.stringify(e.attrs, null, 2)}</pre></details>
                                    )}
                                  </li>
                                ))}
                              </ol>
                            </>
                          )}
                        </div>
                      )}
                    </Panel>
                  </div>
                </>
              )}

              {business && (business.actions.length > 0 || business.decisions.length > 0) && (
                <Panel id="biz" title="Sandbox actions in this conversation" icon="bolt">
                  <ul className="space-y-1 text-sm">
                    {business.actions.map((a) => (<li key={a.id}>{a.type} {a.resource_id}: {stateLabel(a)}</li>))}
                  </ul>
                  <details className="mt-2 text-sm"><summary className="cursor-pointer">Policy decisions ({business.decisions.length})</summary><DecisionList decisions={business.decisions} /></details>
                </Panel>
              )}
              {run.handoff && (
                <Panel id="handoff" title={`Handoff (${run.handoff.priority} priority)`} icon="user">
                  <pre className="whitespace-pre-wrap break-words text-xs">{JSON.stringify(run.handoff.summary, null, 2)}</pre>
                </Panel>
              )}
              {run.suggestion && (
                <section className="card border-amber-400 text-sm">
                  <h2 className="font-semibold">Held back: {run.suggestion.suppressed_reason}</h2>
                  <p className="text-xs text-slate-600">Never sent to the customer.</p>
                  <p className="mt-2 whitespace-pre-wrap break-words">{run.suggestion.content}</p>
                </section>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}
