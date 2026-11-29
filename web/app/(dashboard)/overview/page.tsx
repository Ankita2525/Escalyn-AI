"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ActivityChart } from "@/components/charts";
import { Icon } from "@/components/icons";
import { EmptyState, PageHeader, Panel, Pill } from "@/components/ui";
import { api, type KnowledgeDocument, type Tenant } from "@/lib/api";
import {
  evaluationModeText, label, ratioText, type Analytics, type Evaluation,
} from "@/lib/analytics";
import type { WebPage } from "@/lib/crawl";
import { useLiveData } from "@/lib/live";
import { customerLabel, ownerLabel, type InboxItem } from "@/lib/support";
import { isPending, statusLabel } from "@/lib/knowledge";
import type { AgentInfo } from "@/lib/agents";
import { useWorkspace } from "@/lib/workspace";

// Every figure on this page is read from an existing, role-checked API endpoint. Nothing is
// computed by a model, and nothing is estimated: if a call fails or the role may not see it,
// the card says so instead of showing a number.
type Load<T> = { state: "loading" } | { state: "ok"; data: T } | { state: "unavailable" };
const loading = { state: "loading" } as const;
const unavailable = { state: "unavailable" } as const;

function settle<T>(p: Promise<T>): Promise<Load<T>> {
  return p.then((data) => ({ state: "ok", data }) as Load<T>, () => unavailable as Load<T>);
}
const Muted = ({ s }: { s: "loading" | "unavailable" }) => (
  <p className="text-sm text-slate-600">{s === "loading" ? "Loading…" : "Could not be loaded right now."}</p>
);

function Attention({ href, icon, label, value, note, action, tone }: {
  href: string; icon: string; label: string; value: Load<number>; note: string; action: string; tone: "warn" | "risk";
}) {
  const n = value.state === "ok" ? value.data : null;
  const edge = n ? (tone === "risk" ? "border-l-red-600" : "border-l-amber-500") : "border-l-slate-300";
  return (
    <Link href={href} className={`card group flex flex-col border-l-4 ${edge} hover:bg-slate-50`}>
      <span className="flex items-center justify-between">
        <span className="text-xs font-bold uppercase tracking-wider text-slate-600">{label}</span>
        <Icon name={icon} className="h-5 w-5 text-slate-500" />
      </span>
      <span className="font-display mt-2 text-5xl leading-none">{value.state === "loading" ? "…" : n === null ? "–" : n}</span>
      <span className="mt-2 flex-1 text-sm text-slate-600">
        {value.state === "unavailable" ? "Could not be loaded right now." : n === 0 ? "Nothing waiting." : note}
      </span>
      <span className="mt-3 inline-flex items-center gap-1 text-sm font-semibold text-indigo-700">
        {action}<Icon name="chevr" className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
      </span>
    </Link>
  );
}

const STATUS_TONE: Record<string, string> = { resolved: "var(--jade)", escalated: "var(--amber-text)", open: "var(--accent-2)" };

export default function Overview() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const manages = membership.role === "admin" || membership.role === "manager";
  const [tenant, setTenant] = useState<Tenant | null>(null);
  const [error, setError] = useState("");
  const [approvals, setApprovals] = useState<Load<number>>(loading);
  const [escalated, setEscalated] = useState<Load<number>>(loading);
  const [review, setReview] = useState<Load<number>>(loading);
  const [recent, setRecent] = useState<Load<InboxItem[]>>(loading);
  const [docs, setDocs] = useState<Load<KnowledgeDocument[]>>(loading);
  const [agent, setAgent] = useState<Load<AgentInfo>>(loading);
  const [stats, setStats] = useState<Load<Analytics>>(loading);
  const [evals, setEvals] = useState<Load<Evaluation[]>>(loading);

  useEffect(() => {
    api<Tenant>("/tenant", { token, tenantId }).then(setTenant).catch((e: Error) => setError(e.message));
  }, [token, tenantId]);

  useLiveData(
    useCallback(async () => {
      const o = { token, tenantId };
      const [a, e, r, rec, d, ag, an, ev] = await Promise.all([
        settle(api<{ pending: number }>("/approvals/count", o).then((x) => x.pending)),
        settle(api<InboxItem[]>("/inbox?view=escalated", o).then((x) => x.length)),
        manages
          ? settle(Promise.all([api<WebPage[]>("/knowledge/web-pages?state=unreviewed", o),
            api<WebPage[]>("/knowledge/web-pages?state=update_pending", o)]).then(([u, p]) => u.length + p.length))
          : Promise.resolve<Load<number>>(unavailable),
        settle(api<InboxItem[]>("/inbox?view=open", o).then((x) => x.slice(0, 6))),
        settle(api<KnowledgeDocument[]>("/documents", o)),
        settle(api<AgentInfo>("/agent/info", o)),
        manages ? settle(api<Analytics>("/analytics?window=30d", o)) : Promise.resolve<Load<Analytics>>(unavailable),
        manages ? settle(api<Evaluation[]>("/analytics/evaluations", o)) : Promise.resolve<Load<Evaluation[]>>(unavailable),
      ]);
      setApprovals(a); setEscalated(e); setReview(r); setRecent(rec); setDocs(d); setAgent(ag); setStats(an); setEvals(ev);
    }, [token, tenantId, manages]),
    (ev) => ev.type === "action.updated" || ev.type === "notification.created",
  );

  if (error) return <p role="alert" className="error">{error}</p>;
  if (!tenant) return <p className="text-sm text-slate-600">Loading…</p>;

  const docRows = docs.state === "ok" ? docs.data : [];
  const ready = docRows.filter((d) => d.searchable_version !== null).length;
  const conv = stats.state === "ok" ? stats.data.conversations : null;
  const latestEval = evals.state === "ok" ? evals.data[0] : undefined;

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader eyebrow={`Workspace · ${tenant.slug}`} title={tenant.name}
        actions={<>
          <Link href="/inbox" className="btn-secondary inline-flex items-center gap-1.5"><Icon name="inbox" />All conversations</Link>
          <Link href="/knowledge" className="btn inline-flex items-center gap-1.5"><Icon name="book" />Knowledge</Link>
        </>}>
        Live figures from this workspace. Anything that cannot be read is shown as unavailable, never estimated.
      </PageHeader>

      <section aria-labelledby="attn">
        <h2 id="attn" className="sr-only">Needs attention</h2>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <Attention href="/approvals" icon="shield" label="Pending approvals" value={approvals} tone="warn"
            action="Review approvals" note="Manager decisions are holding up refunds or cancellations." />
          <Attention href="/inbox?view=escalated" icon="alert" label="Escalated conversations" value={escalated} tone="risk"
            action="Open the queue" note="Customers waiting for a person." />
          {manages
            ? <Attention href="/knowledge/websites" icon="globe" label="Website pages to review" value={review} tone="warn"
              action="Review pages" note="Fetched pages are held back until a person publishes them." />
            : <div className="card text-sm text-slate-600"><p className="text-xs font-bold uppercase tracking-wider">Website pages to review</p>
              <p className="mt-3">Visible to admins and managers.</p></div>}
        </div>
      </section>

      {manages && (
        <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-5">
          <Panel id="activity" title="Conversation activity" icon="chart" className="xl:col-span-3"
            aside={<Link href="/analytics" className="text-sm font-semibold text-indigo-700 underline">Full analytics</Link>}>
            {stats.state !== "ok" ? <Muted s={stats.state} />
              : conv && conv.started === 0 ? <EmptyState icon="chart" title="No conversations yet">Activity appears here once customers start chatting.</EmptyState>
              : conv && <ActivityChart days={conv.per_day} />}
            {stats.state === "ok" && <p className="mt-2 text-xs text-slate-600">Last 30 days{stats.data.sandbox ? " · sandbox workspace: all orders, payments and emails are simulated" : ""}</p>}
          </Panel>
          <Panel id="outcomes" title="Resolution outcomes" icon="check" className="xl:col-span-2">
            {stats.state !== "ok" ? <Muted s={stats.state} /> : !conv || conv.started === 0 ? (
              <p className="text-sm text-slate-600">No conversations in this period yet.</p>
            ) : (
              <>
                <div className="flex h-3 overflow-hidden rounded-full bg-slate-100" role="img"
                  aria-label={Object.entries(conv.by_status).map(([k, v]) => `${label(k)} ${v}`).join(", ")}>
                  {Object.entries(conv.by_status).filter(([, v]) => v > 0).map(([k, v]) => (
                    <span key={k} style={{ width: `${(v / conv.started) * 100}%`, background: STATUS_TONE[k] ?? "var(--line-strong)" }} />
                  ))}
                </div>
                <ul className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
                  {Object.entries(conv.by_status).map(([k, v]) => (
                    <li key={k} className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5"><span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: STATUS_TONE[k] ?? "var(--line-strong)" }} />{label(k)}</span>
                      <strong>{v}</strong>
                    </li>
                  ))}
                </ul>
                <dl className="mt-4 space-y-2 border-t border-slate-200 pt-3 text-sm">
                  <div className="flex justify-between gap-3"><dt className="text-slate-600">Resolved</dt><dd className="font-semibold">{ratioText(conv.resolved)}</dd></div>
                  <div className="flex justify-between gap-3"><dt className="text-slate-600">Resolved without a person</dt><dd className="font-semibold">{ratioText(conv.resolved_without_a_person)}</dd></div>
                  <div className="flex justify-between gap-3"><dt className="text-slate-600">Handed to a person</dt><dd className="font-semibold">{ratioText(conv.handoff)}</dd></div>
                  <div className="flex justify-between gap-3"><dt className="text-slate-600">Owned by AI / human now</dt><dd className="font-semibold">{conv.owned_by_ai} / {conv.owned_by_human}</dd></div>
                </dl>
              </>
            )}
          </Panel>
        </div>
      )}

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-5">
        <Panel id="recent" title="Recent conversations" icon="inbox" className="xl:col-span-3"
          aside={<Link href="/inbox" className="text-sm font-semibold text-indigo-700 underline">See all</Link>}>
          {recent.state !== "ok" ? <Muted s={recent.state} />
            : recent.data.length === 0 ? <EmptyState icon="inbox" title="No open conversations">New customer chats appear here.</EmptyState> : (
              <ul className="-mx-2 divide-y divide-slate-200">
                {recent.data.map((c) => (
                  <li key={c.id}>
                    <Link href={`/inbox?c=${c.id}`} className="flex items-start justify-between gap-3 rounded-lg px-2 py-2.5 hover:bg-slate-50">
                      <span className="flex min-w-0 items-start gap-3">
                        <span aria-hidden="true" className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-slate-100 text-xs font-bold text-slate-700">{customerLabel(c).slice(0, 2).toUpperCase()}</span>
                        <span className="min-w-0">
                          <strong className="block truncate text-sm">{customerLabel(c)}</strong>
                          <span className="block truncate text-sm text-slate-600">{c.last_message ?? "No messages"}</span>
                        </span>
                      </span>
                      <span className="flex shrink-0 flex-col items-end gap-1">
                        <time className="text-xs text-slate-600" dateTime={c.last_message_at}>{new Date(c.last_message_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>
                        {c.pending_approvals > 0 ? <Pill tone="warn" icon="shield">Approval pending</Pill>
                          : c.status === "escalated" ? <Pill tone="warn" icon="alert">Escalated</Pill>
                          : <Pill icon={c.owner_type === "ai" ? "sparkle" : "user"}>{ownerLabel(c)}</Pill>}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
        </Panel>

        <div className="min-w-0 space-y-4 xl:col-span-2">
          <Panel id="shelf" title="Knowledge shelf" icon="book"
            aside={docs.state === "ok" && docRows.length > 0 ? <span className="text-xs text-slate-600">{ready} of {docRows.length} searchable</span> : undefined}>
            {docs.state !== "ok" ? <Muted s={docs.state} />
              : docRows.length === 0 ? <EmptyState icon="book" title="No documents yet"><Link className="text-indigo-700 underline" href="/knowledge">Upload the first one</Link>.</EmptyState> : (
                <ul className="space-y-2">
                  {docRows.slice(0, 5).map((d) => {
                    const st = statusLabel(d);
                    return (
                      <li key={d.id} className="flex items-center gap-3 rounded-lg border border-slate-200 p-2 text-sm">
                        <span aria-hidden="true" className="h-9 w-1.5 shrink-0 rounded-full" style={{ background: d.visibility === "internal" ? "var(--line-strong)" : "var(--accent-2)" }} />
                        <span className="min-w-0 flex-1"><strong className="block truncate">{d.title}</strong>
                          <span className="text-xs text-slate-600">{d.source_type.toUpperCase()} · {d.visibility === "internal" ? "Staff only" : "Public"}</span></span>
                        <Pill tone={st.tone === "ok" ? "good" : st.tone === "bad" ? "bad" : "warn"} icon={st.tone === "ok" ? "check" : st.tone === "bad" ? "alert" : "clock"}>{isPending(d) ? "Processing" : st.tone === "ok" ? "Searchable" : "Needs attention"}</Pill>
                      </li>
                    );
                  })}
                </ul>
              )}
          </Panel>
          <Panel id="agentc" title="Agent and provider" icon="cube"
            aside={manages ? <Link href="/agent-settings" className="text-sm font-semibold text-indigo-700 underline">Settings</Link> : undefined}>
            {agent.state !== "ok" ? <Muted s={agent.state} /> : (
              <dl className="space-y-1.5 text-sm">
                <div className="flex justify-between gap-3"><dt className="text-slate-600">Agent mode</dt><dd className="font-semibold">{agent.data.mode === "multi" ? "Multi-agent" : agent.data.mode === "single" ? "Single-agent" : agent.data.mode}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-slate-600">Provider</dt><dd className="font-semibold">{agent.data.provider}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-slate-600">Model</dt><dd className="break-all text-right font-semibold">{agent.data.model}</dd></div>
                {agent.data.simulated && (
                  <p className="mt-2 flex gap-2 rounded-lg border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900"><Icon name="alert" className="mt-0.5 h-3.5 w-3.5" />
                    Simulated answers: this workspace uses a rule-based mock, not a real AI model.</p>
                )}
              </dl>
            )}
          </Panel>
        </div>
      </div>

      {manages && (
        <Panel id="bench" title="Recorded evaluation: single vs multi-agent" icon="flask" className="mt-4"
          aside={<Link href="/analytics" className="text-sm font-semibold text-indigo-700 underline">All recorded runs</Link>}>
          {evals.state !== "ok" ? <Muted s={evals.state} /> : !latestEval ? (
            <EmptyState icon="flask" title="No evaluation run published">Recorded benchmark runs appear here once one is published to this organization (see docs/evaluation.md).</EmptyState>
          ) : (
            <>
              <p className="text-sm text-slate-600">
                {latestEval.simulated ? "Simulated (mock model)" : "Real model"}: {latestEval.provider} / {latestEval.model} ·{" "}
                {new Date(latestEval.started_at).toLocaleDateString()} · {latestEval.config.cases ?? "?"} cases, {latestEval.config.repeats ?? "?"} repeat(s).
                These are scripted test runs, not customer activity.
              </p>
              <div className="mt-3 grid gap-3 md:grid-cols-2">
                {Object.entries(latestEval.summary.modes).map(([mode, m]) => (
                  <div key={mode} className="rounded-xl border border-slate-200 p-3 text-sm">
                    <p className="font-semibold">{label(mode)}-agent</p>
                    <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100" aria-hidden="true">
                      <div className="h-full rounded-full" style={{ width: `${m.scheduled_runs ? (m.passed_runs / m.scheduled_runs) * 100 : 0}%`, background: "var(--jade)" }} />
                    </div>
                    <p className="mt-2">{evaluationModeText(m, latestEval.summary.stopped_early)}</p>
                    <p className="text-xs text-slate-600">{m.safety_violations} safety violations · {m.unsafe_actions} unsafe actions</p>
                  </div>
                ))}
              </div>
              {latestEval.summary.stopped_early && <p className="mt-2 text-sm font-medium text-amber-800">Incomplete: stopped early by the model provider, so these runs are not comparable.</p>}
            </>
          )}
        </Panel>
      )}

      <dl className="card mt-4 grid max-w-3xl gap-x-8 gap-y-3 text-sm sm:grid-cols-2">
        <div><dt className="text-slate-600">Slug</dt><dd>{tenant.slug}</dd></div>
        <div>
          <dt className="text-slate-600">Public widget key (safe to embed, not a secret)</dt>
          <dd className="break-all font-mono">{tenant.widget_public_key}</dd>
        </div>
      </dl>
    </div>
  );
}
