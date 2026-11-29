"use client";

import { useCallback, useEffect, useState } from "react";
import { Pill } from "@/components/ui";
import { api, type Member, type Role } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace";

const ROLES: Role[] = ["admin", "manager", "operator"];

export default function Members() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const isAdmin = membership.role === "admin";
  const allowed = membership.role !== "operator";
  const [members, setMembers] = useState<Member[] | null>(null);
  const [error, setError] = useState("");
  const [form, setForm] = useState({ name: "", email: "", role: "operator" as Role });

  const load = useCallback(
    () => api<Member[]>("/members", { token, tenantId }).then(setMembers),
    [token, tenantId],
  );

  useEffect(() => {
    if (allowed) load().catch((e: Error) => setError(e.message));
  }, [allowed, load]);

  async function change(path: string, method: string, body?: unknown): Promise<boolean> {
    setError("");
    try {
      await api(path, { method, body, token, tenantId });
      await load();
      return true;
    } catch (e) {
      setError((e as Error).message);
      await load().catch(() => {});
      return false;
    }
  }

  if (!allowed) return <p className="text-sm">Your role cannot view members.</p>;
  return (
    <div className="mx-auto max-w-5xl">
      <p className="eyebrow">Administration</p>
      <h1 className="mt-1">Members</h1>
      {error && <p role="alert" className="error mt-3">{error}</p>}
      {!members ? (
        <p className="mt-4 text-sm text-slate-600">Loading…</p>
      ) : (
        <div className="card mt-6 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="text-xs uppercase tracking-wider text-slate-600"><th className="pb-2 font-semibold">Name</th><th className="font-semibold">Email</th><th className="font-semibold">Role</th><th /></tr>
            </thead>
            <tbody>
              {members.map((m) => (
                <tr key={m.id} className="border-t border-slate-200">
                  <td className="py-2.5"><span className="flex items-center gap-2.5"><span aria-hidden="true" className="grid h-8 w-8 place-items-center rounded-full bg-indigo-50 text-xs font-bold text-indigo-700">{m.name.split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase()}</span><span className="font-medium">{m.name}</span></span></td>
                  <td>{m.email}</td>
                  <td>
                    {isAdmin ? (
                      <select aria-label={`Role for ${m.email}`} value={m.role}
                        className="rounded-md border border-slate-300 bg-white px-2 py-1"
                        onChange={(e) =>
                          change(`/members/${m.id}`, "PATCH", { role: e.target.value })}>
                        {ROLES.map((r) => <option key={r}>{r}</option>)}
                      </select>
                    ) : <Pill tone="brand" icon="user">{m.role}</Pill>}
                  </td>
                  <td className="text-right">
                    {isAdmin && (
                      <button className="rounded-md px-2 py-1 text-sm font-medium text-red-700 hover:bg-red-50"
                        onClick={() => window.confirm(`Remove ${m.email}?`) &&
                          change(`/members/${m.id}`, "DELETE")}>
                        Remove
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {isAdmin && (
        <form className="card mt-6 grid gap-3 sm:grid-cols-4"
          onSubmit={async (e) => {
            e.preventDefault();
            if (await change("/members", "POST", form))
              setForm({ name: "", email: "", role: "operator" });
          }}>
          <input aria-label="Name" placeholder="Name" required className="input"
            value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <input aria-label="Email" placeholder="Email" type="email" required className="input"
            value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          <select aria-label="Role" className="input" value={form.role}
            onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
            {ROLES.map((r) => <option key={r}>{r}</option>)}
          </select>
          <button className="btn">Add member</button>
        </form>
      )}
    </div>
  );
}
