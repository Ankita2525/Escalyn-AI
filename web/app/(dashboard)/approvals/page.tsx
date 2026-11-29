"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ActionCard } from "@/components/action-card";
import { ActionHistory } from "@/components/action-history";
import { ApprovalCard } from "@/components/approval-card";
import { StaffActionButtons } from "@/components/staff-action-buttons";
import { EmptyState, PageHeader, Pill, type PillTone } from "@/components/ui";
import { stateLabel, stateTone, type Action, type ActionDetail } from "@/lib/actions";
import { api } from "@/lib/api";
import { useLiveData } from "@/lib/live";
import { dollars, type ApprovalItem } from "@/lib/support";
import { useWorkspace } from "@/lib/workspace";

const TABS = [
  ["pending", "Waiting for approval"],
  ["history", "Decision history"],
  ["actions", "All actions and recovery"],
] as const;
type Tab = (typeof TABS)[number][0];
const TONE_PILL: Record<"good" | "bad" | "warn" | "wait", PillTone> = { good: "good", bad: "bad", warn: "warn", wait: "neutral" };

export default function Approvals() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [tab, setTab] = useState<Tab>("pending");
  const [data, setData] = useState<{ tab: Tab; queue: ApprovalItem[]; all: Action[] } | null>(
    null,
  );
  const [detail, setDetail] = useState<ActionDetail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useLiveData(
    useCallback(async () => {
      try {
        if (tab === "actions") {
          const all = await api<Action[]>("/actions", { token, tenantId });
          setData({ tab, queue: [], all });
        } else {
          const queue = await api<ApprovalItem[]>(`/approvals?view=${tab}`, { token, tenantId });
          setData({ tab, queue, all: [] });
        }
      } catch (e) {
        setError((e as Error).message);
      }
    }, [tab, token, tenantId]),
    (e) => e.type === "action.updated",
  );

  const open = (id: string) =>
    api<ActionDetail>(`/actions/${id}`, { token, tenantId })
      .then(setDetail)
      .catch((e: Error) => setError(e.message));

  async function run(path: string, body?: unknown) {
    setBusy(true);
    setError("");
    try {
      const updated = await api<Action>(path, { method: "POST", token, tenantId, body });
      await open(updated.id);
    } catch (e) {
      setError((e as Error).message);
    }
    refresh();
    setBusy(false);
  }

  const current = data?.tab === tab ? data : null;
  const rows: { id: string; action: Action; who: string | null; amount: string | null; item?: ApprovalItem }[] = current
    ? current.tab === "actions"
      ? current.all.map((a) => ({ id: a.id, action: a, who: null, amount: null }))
      : current.queue.map((i) => ({ id: i.action.id, action: i.action, who: i.customer_name ?? i.customer_email, amount: dollars(i.amount_cents, i.currency), item: i }))
    : [];
  const [pick, setPick] = useState<string | null>(null);
  const chosen = rows.find((r) => r.id === pick) ?? rows[0];
  const chosenId = chosen?.id;
  useEffect(() => {
    // The selected action's audit history is read-only data; nothing is executed by viewing it.
    if (!chosenId) return;
    let live = true;
    api<ActionDetail>(`/actions/${chosenId}`, { token, tenantId })
      .then((d) => { if (live) setDetail(d); })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [chosenId, token, tenantId, current?.queue.length, current?.all.length]);

  return (
    <div className="mx-auto max-w-[1500px]">
      <PageHeader eyebrow="Customer operations · Trust & action center" title="Approvals">
        SANDBOX actions only. Refunds above the approval threshold wait here for a manager or admin.
        Nothing is approved, executed or retried automatically; an unknown outcome must be checked before anything is sent again.
      </PageHeader>
      <div role="group" aria-label="View" className="theme-seg !flex w-fit max-w-full flex-wrap !rounded-xl">
        {TABS.map(([value, label]) => (
          <button key={value} type="button" aria-pressed={tab === value}
            className="!h-9 !rounded-lg !px-3 !text-sm"
            style={tab === value ? { background: "var(--surface-raised)", color: "var(--text)", boxShadow: "var(--shadow-1)" } : undefined}
            onClick={() => { setDetail(null); setPick(null); setTab(value); }}>
            {label}
            {value === "pending" && current?.tab === "pending" && <span className="ml-1.5 rounded-full bg-amber-200 px-1.5 text-xs font-bold text-amber-950">{current.queue.length}</span>}
          </button>
        ))}
      </div>
      {error && <p role="alert" className="error mt-3">{error}</p>}
      <div className="mt-4 grid items-start gap-4 lg:grid-cols-[22rem_minmax(0,1fr)]">
        <section aria-label="Queue" className="card !p-0 lg:sticky lg:top-20 lg:max-h-[calc(100vh-7rem)] lg:overflow-y-auto">
          {!current && <p className="p-4 text-sm text-slate-600">Loading…</p>}
          {current && rows.length === 0 && (
            <div className="p-4">
              <EmptyState icon={tab === "pending" ? "shield" : "clock"}
                title={tab === "pending" ? "All clear" : tab === "history" ? "No decisions yet" : "No actions yet"}>
                {tab === "pending"
                  ? "Nothing is waiting for a manager. Refunds above the limit appear here after the customer confirms them."
                  : tab === "history" ? "Approved and rejected requests are kept here with who decided and when."
                  : "Actions proposed by the assistant appear here, with recovery options if an outcome is unknown."}
              </EmptyState>
            </div>
          )}
          <ul className="divide-y divide-slate-200">
            {rows.map((r) => (
              <li key={r.id}>
                <button type="button" aria-current={r.id === chosenId ? "true" : undefined} onClick={() => setPick(r.id)}
                  className="flex w-full flex-col gap-1 border-l-[3px] border-transparent p-3 text-left text-sm hover:bg-slate-100 aria-[current=true]:border-indigo-700 aria-[current=true]:bg-indigo-50">
                  <span className="flex items-start justify-between gap-2">
                    <strong className="first-letter:uppercase">{r.action.summary}</strong>
                    {r.amount && <span className="shrink-0 font-semibold">{r.amount}</span>}
                  </span>
                  <span className="text-xs text-slate-600">{r.who ? `${r.who} · ` : ""}{new Date(r.action.created_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</span>
                  <span><Pill tone={r.action.state === "awaiting_approval" || r.action.state === "awaiting_confirmation" ? "warn" : TONE_PILL[stateTone(r.action.state)]} icon={r.action.state === "succeeded" ? "check" : r.action.state === "awaiting_approval" ? "shield" : r.action.state === "failed" || r.action.state === "unknown_outcome" ? "alert" : "clock"}>{stateLabel(r.action)}</Pill></span>
                </button>
              </li>
            ))}
          </ul>
        </section>
        <div className="min-w-0 space-y-4">
          {chosen?.item && (
            <ApprovalCard key={chosen.id} item={chosen.item} role={membership.role} busy={busy}
              history={() => void open(chosen.id)}
              decide={(verb, note) => void run(`/actions/${chosen.id}/${verb}`, {
                params_hash: chosen.item!.action.params_hash, note,
              })} />
          )}
          {chosen && !chosen.item && (
            <ActionCard action={chosen.action} wide>
              <StaffActionButtons action={chosen.action} role={membership.role} busy={busy}
                run={(path, body) => void run(path, body)} />
            </ActionCard>
          )}
          {!chosen && current && (
            <div className="card"><EmptyState icon="shield" title="Select an action">Choose an item from the queue to see its eligibility checks, timeline and audit history.</EmptyState></div>
          )}
          {detail && chosen && detail.id === chosen.id && (
            <section aria-label="Action history" className="card text-sm">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="font-display text-xl">Audit history</h2>
                <Link className="text-sm font-semibold text-indigo-700 underline" href="/traces">Open traces</Link>
              </div>
              <p className="mt-1 break-all text-xs text-slate-600">Idempotency key {detail.idempotency_key}</p>
              <ActionHistory detail={detail} />
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
