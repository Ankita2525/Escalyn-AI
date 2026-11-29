"use client";

import { useEffect, useState } from "react";
import { Icon } from "@/components/icons";
import { PageHeader } from "@/components/ui";
import { StatusBadge } from "@/components/status";
import { api } from "@/lib/api";
import { formatSetting, type AgentSettings } from "@/lib/system";
import { useWorkspace } from "@/lib/workspace";

const GROUP_ICON: Record<string, string> = {
  runtime: "cube", budgets: "clock", retrieval: "search", policy: "shield", verification: "lock", limits: "refresh",
};
type Flow = { name: string; icon: string; text: string; tag: string };
const FLOW_BEFORE: Flow[] = [
  { name: "Input guard", icon: "shield", tag: "Rules, no model", text: "Deterministic checks on the message; may route straight to a person." },
  { name: "Supervisor", icon: "route", tag: "Model", text: "Chooses which specialists run. It does not answer or act itself." },
];
const SPECIALISTS: Flow[] = [
  { name: "Knowledge agent", icon: "book", tag: "Model + verifier", text: "Retrieves cited passages and drafts a grounded answer; a separate verifier checks each quoted claim." },
  { name: "Transaction agent", icon: "bolt", tag: "Model + policy code", text: "Looks up orders for a verified customer and can only propose actions; policy code and people decide." },
];
const FLOW_AFTER: Flow[] = [
  { name: "Review · synthesize · output guard · publish", icon: "send", tag: "Mostly deterministic", text: "Merges results, composes the reply, checks it and publishes only if ownership and version still match." },
];

function FlowCard({ name, icon, text, tag }: Flow) {
  return (
    <div className="min-w-0 flex-1 rounded-xl border border-slate-200 bg-slate-100 p-3.5">
      <span className="flex items-center gap-2">
        <span aria-hidden="true" className="grid h-8 w-8 place-items-center rounded-lg bg-indigo-50 text-indigo-700" style={{ border: "1px solid var(--accent-line)" }}>
          <Icon name={icon} className="h-4 w-4" />
        </span>
        <span className="text-[11px] font-bold uppercase tracking-wider text-slate-600">{tag}</span>
      </span>
      <p className="font-display mt-2 text-lg leading-tight">{name}</p>
      <p className="mt-1 text-sm text-slate-600">{text}</p>
    </div>
  );
}

export default function AgentSettingsPage() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const allowed = membership.role === "admin" || membership.role === "manager";
  const [data, setData] = useState<AgentSettings | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!allowed) return;
    let current = true;
    api<AgentSettings>("/agent-settings", { token, tenantId })
      .then((d) => { if (current) { setData(d); setError(""); } })
      .catch((e: Error) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [allowed, token, tenantId]);

  if (!allowed)
    return (
      <>
        <PageHeader eyebrow="AI intelligence" title="Agent settings" />
        <p className="card text-sm">Agent settings are available to admins and managers.</p>
      </>
    );

  return (
    <div className="mx-auto max-w-[1500px]">
      <PageHeader eyebrow="AI intelligence" title="Agent settings"
        actions={data && !data.editable ? <StatusBadge tone="neutral" label="Read-only" /> : undefined}>
        The values the running system enforces right now. {data?.source}
      </PageHeader>

      <section aria-labelledby="arch" className="card">
        <h2 id="arch" className="font-display text-xl">How a customer turn is routed</h2>
        <p className="mt-1 max-w-4xl text-sm text-slate-600">
          In multi-agent mode the supervisor decides, per turn, which specialists run: none, one, or both at the same time.
          The verifier and the policy engine are checks inside those specialists, not extra steps every turn takes. Any stage can hand the turn to a person.
          Single-agent mode replaces the supervisor and specialists with one model call. Which path a real turn took is shown on the Traces page.
        </p>
        <div className="mt-5 flex flex-col items-stretch gap-3 lg:flex-row lg:items-center">
          {FLOW_BEFORE.map((a) => <FlowCard key={a.name} {...a} />)}
          <Icon name="chevr" className="hidden h-5 w-5 shrink-0 text-indigo-700 lg:block" />
          <div className="flex-1 rounded-2xl border border-dashed border-slate-400 p-3">
            <p className="text-center text-[11px] font-bold uppercase tracking-wider text-slate-600">Only the specialists the supervisor routes to · may run in parallel</p>
            <div className="mt-2 grid gap-3 md:grid-cols-2">
              {SPECIALISTS.map((a) => <FlowCard key={a.name} {...a} />)}
            </div>
          </div>
          <Icon name="chevr" className="hidden h-5 w-5 shrink-0 text-indigo-700 lg:block" />
          {FLOW_AFTER.map((a) => <FlowCard key={a.name} {...a} />)}
        </div>
        <p className="mt-4 flex items-center gap-2 text-sm text-slate-600">
          <Icon name="user" className="h-4 w-4 text-indigo-700" />
          People stay in the loop: any stage can escalate to a person, and staff can take over any conversation, approve or reject actions, and release it back.
        </p>
      </section>

      {error && <p role="alert" className="error mt-4">Could not load agent settings: {error}</p>}
      {!data && !error && <p role="status" className="mt-6 text-sm">Loading agent settings…</p>}
      {data && (
        <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2 2xl:grid-cols-3">
          {data.groups.map((group) => (
            <section key={group.id} aria-label={group.title} className="card text-sm">
              <h2 className="font-display flex items-center gap-2 text-xl">
                <Icon name={GROUP_ICON[group.id] ?? "sliders"} className="h-[18px] w-[18px] text-indigo-700" />{group.title}
              </h2>
              <p className="mt-1 text-slate-600">{group.description}</p>
              <table className="mt-3 w-full">
                <thead className="sr-only">
                  <tr><th>Setting</th><th>Value</th></tr>
                </thead>
                <tbody>
                  {group.items.map((item) => (
                    <tr key={item.key} className="border-t border-slate-200 align-top first:border-t-0">
                      <th scope="row" className="py-2 pr-3 text-left font-normal">
                        {item.label}
                        <code className="block break-all text-xs text-slate-500">{item.key}</code>
                      </th>
                      <td className="py-2 text-right font-semibold tabular-nums">
                        {formatSetting(item)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
