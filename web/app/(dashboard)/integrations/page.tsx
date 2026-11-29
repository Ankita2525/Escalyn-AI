"use client";

import { useEffect, useRef, useState } from "react";
import { FaultPanel } from "@/components/fault-panel";
import { Field, StatusBadge } from "@/components/status";
import { label, ranked } from "@/lib/analytics";
import { api } from "@/lib/api";
import {
  callTotals, healthView, indexView, modelView, type Integrations, type View,
} from "@/lib/system";
import { useWorkspace } from "@/lib/workspace";

function Card({ title, view, children }: { title: string; view: View; children: React.ReactNode }) {
  return (
    <section aria-label={title} className="card flex flex-col text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold">{title}</h2>
        <StatusBadge tone={view.tone} label={view.label} />
      </div>
      <p className="mt-2 text-slate-700">{view.detail}</p>
      <dl className="mt-3">{children}</dl>
    </section>
  );
}

function Counts({ counts, empty }: { counts: Record<string, number>; empty: string }) {
  const rows = ranked(counts);
  if (rows.length === 0) return <span className="font-normal text-slate-600">{empty}</span>;
  return <>{rows.map(([name, n]) => `${label(name)} ${n}`).join(" · ")}</>;
}

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "Never");

export default function IntegrationsPage() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const allowed = membership.role === "admin" || membership.role === "manager";
  const [data, setData] = useState<Integrations | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [loading, setLoading] = useState(false);
  const latest = useRef(0);

  useEffect(() => {
    if (!allowed) return;
    const request = ++latest.current;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoading(true);
    api<Integrations>("/integrations", { token, tenantId })
      .then((d) => { if (request === latest.current) { setData(d); setError(""); } })
      .catch((e: Error) => { if (request === latest.current) setError(e.message); })
      .finally(() => { if (request === latest.current) setLoading(false); });
  }, [allowed, attempt, token, tenantId]);

  if (!allowed)
    return (
      <>
        <p className="eyebrow">Developer tools</p>
      <h1 className="mt-1">Integrations</h1>
        <p className="card mt-4 text-sm">Integrations are available to admins and managers.</p>
      </>
    );

  const calls = data ? callTotals(data.model.calls_24h) : null;
  return (
    <>
      <p className="eyebrow">Developer tools</p>
      <h1 className="mt-1">Integrations</h1>
      <p className="mt-1 max-w-3xl text-sm text-slate-600">
        Read-only. The commerce status is a live health check made when this page loads; activity
        is read from {membership.tenant_name}&apos;s own records for the last 24 hours. Connections
        are configured by the deployment&apos;s environment variables, not on this page.
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button className="btn-secondary" disabled={loading} onClick={() => setAttempt((n) => n + 1)}>
          {loading ? "Checking…" : "Check again"}
        </button>
        {data && (
          <p className="text-xs text-slate-600">Checked {when(data.commerce.checked_at)}</p>
        )}
      </div>
      {error && <p role="alert" className="error mt-4">Could not load integrations: {error}</p>}
      {!data && !error && <p role="status" className="mt-6 text-sm">Checking integrations…</p>}
      {data && (
        <div className="mt-6 grid gap-4 lg:grid-cols-2 2xl:grid-cols-3">
          <Card title="Commerce system" view={healthView(data.commerce.health)}>
            <Field name="Integration">
              {data.commerce.kind === "sandbox_commerce" ? "Sandbox commerce (SANDBOX)" : data.commerce.kind}
            </Field>
            <Field name="Timeouts">
              {data.commerce.request_timeout_seconds} s request, {data.commerce.connect_timeout_seconds} s connect
            </Field>
            <Field name="Actions created (24 h)">
              <Counts counts={data.commerce.actions_24h} empty="None" />
            </Field>
            <Field name="Business tool results (24 h)">
              <Counts counts={data.commerce.lookups_24h} empty="None" />
            </Field>
          </Card>

          <Card title="Language model" view={modelView(data.model)}>
            <Field name="Provider">{data.model.provider}</Field>
            <Field name="Default model">{data.model.default_model}</Field>
            <Field name="Model calls (24 h)">
              {calls && calls.total > 0
                ? `${calls.total} (${calls.ok} succeeded, ${calls.failed} failed)`
                : <span className="font-normal text-slate-600">None recorded</span>}
            </Field>
            {data.model.calls_24h.length > 0 && (
              <Field name="By outcome">
                {data.model.calls_24h.map((r) => (
                  `${label(r.status)} ${r.calls}${r.simulated ? " (mock)" : ""}`
                )).join(" · ")}
              </Field>
            )}
            <Field name="Last model call">{when(data.model.last_call_at)}</Field>
            <div className="border-t border-slate-100 pt-1.5">
              <details>
                <summary className="cursor-pointer text-slate-600">Model per agent</summary>
                <dl className="mt-1">
                  {Object.entries(data.model.role_models).map(([role, model]) => (
                    <Field key={role} name={label(role)}>{model}</Field>
                  ))}
                </dl>
              </details>
            </div>
          </Card>

          <Card title="Knowledge index" view={indexView(data.embeddings)}>
            <Field name="Embedding provider">{data.embeddings.provider}</Field>
            <Field name="Configured model">{data.embeddings.model}</Field>
            <Field name="Indexed documents">{data.embeddings.indexed_documents}</Field>
            <Field name="Chunks">{data.embeddings.chunks}</Field>
          </Card>
        </div>
      )}
      {data && (
        <section aria-label="Failure demonstrations" className="mt-8 max-w-3xl">
          <h2 className="text-lg font-semibold">Failure demonstrations</h2>
          {!data.commerce.failure_injection_available ? (
            <p className="mt-1 text-sm text-slate-600">Not available in production.</p>
          ) : membership.role === "admin" ? (
            <div className="mt-3"><FaultPanel token={token} tenantId={tenantId} /></div>
          ) : (
            <p className="mt-1 text-sm text-slate-600">
              Sandbox failure injection is available to admins.
            </p>
          )}
        </section>
      )}
    </>
  );
}
