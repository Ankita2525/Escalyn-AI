"use client";

import { useCallback, useEffect, useState } from "react";
import { Icon } from "@/components/icons";
import { EmptyState, PageHeader } from "@/components/ui";
import { StatusBadge } from "@/components/status";
import { api } from "@/lib/api";
import {
  EXPIRY_CHOICES, PROFILE_TEXT, relative, type IssuedCredential, type McpCredential,
  type McpProfile,
} from "@/lib/mcp";
import { useWorkspace } from "@/lib/workspace";

const TONE = { active: "good", expired: "neutral", revoked: "neutral" } as const;

export default function McpAccessPage() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [rows, setRows] = useState<McpCredential[] | null>(null);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [profile, setProfile] = useState<McpProfile>("staff-read");
  const [hours, setHours] = useState(8);
  const [issued, setIssued] = useState<IssuedCredential | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<McpCredential[]>("/mcp/credentials", { token, tenantId })
      .then((r) => { setRows(r); setError(""); })
      .catch((e: Error) => setError(e.message));
  }, [token, tenantId]);
  useEffect(load, [load]);

  async function issue(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setCopied(false);
    try {
      const result = await api<IssuedCredential>("/mcp/credentials", {
        method: "POST", token, tenantId,
        body: { name: name.trim(), profile, expires_in_hours: hours },
      });
      setIssued(result); // kept in memory only, never stored in the browser
      setName("");
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function revoke(id: string) {
    try {
      await api(`/mcp/credentials/${id}/revoke`, { method: "POST", token, tenantId });
      if (issued?.credential.id === id) setIssued(null);
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const [filter, setFilter] = useState<"all" | "active" | "revoked" | "expired">("all");
  const shown = rows?.filter((r) => filter === "all" || r.status === filter) ?? [];
  const count = (f: string) => rows?.filter((r) => r.status === f).length ?? 0;

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader eyebrow="Developer tools" title="MCP access">
        Credentials for the local Escalyn MCP server, so an MCP client such as Claude Desktop can
        read your inbox and knowledge as you. A credential can never do more than your role, and
        never approves, confirms, refunds, cancels or messages customers. Setup: docs/mcp.md.
      </PageHeader>

      <div className="grid items-start gap-4 2xl:grid-cols-[26rem_minmax(0,1fr)]">
        <div className="space-y-4 2xl:sticky 2xl:top-20">
          <form onSubmit={issue} className="card max-w-xl space-y-3 text-sm 2xl:max-w-none" aria-label="Issue a credential">
            <h2 className="font-display flex items-center gap-2 text-xl"><Icon name="key" className="h-[18px] w-[18px] text-indigo-700" />Issue a credential</h2>
            <label className="block text-xs text-slate-600">
              Name
              <input className="input mt-1" required maxLength={80} value={name}
                placeholder="e.g. My laptop" onChange={(e) => setName(e.target.value)} />
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label className="text-xs text-slate-600">
                Access
                <select className="input mt-1" value={profile}
                  onChange={(e) => setProfile(e.target.value as McpProfile)}>
                  <option value="staff-read">Read only</option>
                  <option value="staff-ops">Read + internal operations</option>
                </select>
              </label>
              <label className="text-xs text-slate-600">
                Expires after
                <select className="input mt-1" value={hours}
                  onChange={(e) => setHours(Number(e.target.value))}>
                  {EXPIRY_CHOICES.map(([h, text]) => <option key={h} value={h}>{text}</option>)}
                </select>
              </label>
            </div>
            <div className="rounded-lg border border-indigo-300 bg-indigo-50 p-3 text-xs text-slate-800">
              <p className="font-semibold">{profile === "staff-ops" ? "Read + internal operations" : "Read only"}</p>
              <p className="mt-1">{PROFILE_TEXT[profile]}</p>
            </div>
            <ul className="space-y-1 text-xs text-slate-600">
              <li className="flex gap-1.5"><Icon name="check" className="mt-0.5 h-3 w-3 text-green-700" />Limited to your role in this organization</li>
              <li className="flex gap-1.5"><Icon name="check" className="mt-0.5 h-3 w-3 text-green-700" />Shown once, stored only as a hash, revocable at any time</li>
              <li className="flex gap-1.5"><Icon name="lock" className="mt-0.5 h-3 w-3 text-red-700" />Cannot approve, confirm, refund, cancel or message customers</li>
            </ul>
            <button className="btn w-full" disabled={busy || !name.trim()}>Issue credential</button>
          </form>

          {issued && (
            <section aria-label="New credential" aria-live="polite"
              className="rounded-xl border border-amber-400 bg-amber-50 p-4 text-sm text-amber-950">
              <p className="font-semibold">Copy this credential now. It will not be shown again.</p>
              <code className="mt-2 block break-all rounded bg-white p-2 font-mono text-xs text-slate-900">
                {issued.secret}
              </code>
              <div className="mt-2 flex flex-wrap items-center gap-3">
                <button type="button" className="btn-secondary"
                  onClick={async () => {
                    await navigator.clipboard.writeText(issued.secret);
                    setCopied(true);
                  }}>
                  {copied ? "Copied" : "Copy"}
                </button>
                <button type="button" className="btn-secondary" onClick={() => setIssued(null)}>
                  I have saved it
                </button>
              </div>
              <p className="mt-2 text-xs">
                Save it in a file only you can read (<code>chmod 600</code>) and point
                ESCALYN_MCP_CREDENTIAL_FILE at it. Never paste it into a chat, a ticket or a
                repository.
              </p>
            </section>
          )}
        </div>

        <section aria-label="Credentials" className="min-w-0">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <h2 className="font-display text-xl">
              {membership.role === "admin" ? "Credentials in this organization" : "Your credentials"}
            </h2>
            <div role="group" aria-label="Filter credentials" className="flex gap-1.5">
              {(["all", "active", "revoked", "expired"] as const).map((f) => (
                <button key={f} type="button" aria-pressed={filter === f} onClick={() => setFilter(f)}
                  className="rounded-full border border-slate-300 bg-white px-3 py-1 text-xs font-semibold text-slate-700 aria-pressed:border-indigo-700 aria-pressed:bg-indigo-50 aria-pressed:text-slate-900">
                  {f[0].toUpperCase() + f.slice(1)}{rows ? ` · ${f === "all" ? rows.length : count(f)}` : ""}
                </button>
              ))}
            </div>
          </div>
          {error && <p role="alert" className="error mb-2">{error}</p>}
          {!rows && !error && <p role="status" className="text-sm">Loading…</p>}
          {rows && rows.length === 0 && <div className="card"><EmptyState icon="key" title="No credentials yet">Issue one to connect an MCP client. Revoked and expired credentials stay listed for the record.</EmptyState></div>}
          {rows && rows.length > 0 && shown.length === 0 && <p className="card text-sm">No {filter} credentials.</p>}
          {shown.length > 0 && (
            <div className="card relative overflow-x-auto !p-0" data-scroll-area>
              <table className="w-full min-w-[720px] text-sm">
                <thead className="text-left text-xs uppercase tracking-wider text-slate-600">
                  <tr>
                    <th className="py-2.5 pl-4 pr-3 font-semibold">Name</th>
                    <th className="py-2.5 pl-4 pr-3 font-semibold">Access</th>
                    {membership.role === "admin" && <th className="py-2.5 pl-4 pr-3 font-semibold">Owner</th>}
                    <th className="py-2.5 pl-4 pr-3 font-semibold">Starts with</th>
                    <th className="py-2.5 pl-4 pr-3 font-semibold">Expires</th>
                    <th className="py-2.5 pl-4 pr-3 font-semibold">Last used</th>
                    <th className="py-2.5 pl-4 pr-3 font-semibold">Status</th>
                    <th className="py-2.5 pr-4 font-semibold"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((r) => (
                    <tr key={r.id} className="border-t border-slate-200">
                      <td className="py-2.5 pl-4 pr-3 font-medium">{r.name}</td>
                      <td className="py-2.5 pr-3">{r.profile === "staff-ops" ? "Read + ops" : "Read only"}</td>
                      {membership.role === "admin" && <td className="py-2.5 pr-3">{r.user_name}</td>}
                      <td className="py-2.5 pr-3 font-mono text-xs">{r.display_prefix}…</td>
                      <td className="py-2.5 pr-3">{relative(r.expires_at)}</td>
                      <td className="py-2.5 pr-3">{relative(r.last_used_at)}</td>
                      <td className="py-2.5 pr-3"><StatusBadge tone={TONE[r.status]} label={r.status} /></td>
                      <td className="py-2.5 pr-4 text-right">
                        {r.status === "active" && (
                          <button type="button" className="btn-secondary !px-3 !py-1.5"
                            aria-label={`Revoke ${r.name}`} onClick={() => revoke(r.id)}>
                            Revoke
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
