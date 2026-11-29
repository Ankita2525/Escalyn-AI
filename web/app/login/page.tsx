"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { BrandMark } from "@/components/brand";
import { Icon } from "@/components/icons";
import { ThemeControl } from "@/components/theme-control";
import { api, type Me } from "@/lib/api";
import { session } from "@/lib/session";

// The seeded development identities (authentication is unchanged: /auth/dev/login with the email).
const ROLES: { email: string; title: string; sub: string; icon: string }[] = [
  { email: "admin@acme.example", title: "Administrator", sub: "Configure and manage the workspace", icon: "shield" },
  { email: "manager@acme.example", title: "Support manager", sub: "Review and approve business actions", icon: "users" },
  { email: "operator@acme.example", title: "Support specialist", sub: "Manage customer conversations", icon: "headset" },
];
const OTHERS: { email: string; title: string; sub: string }[] = [
  { email: "admin@globex.example", title: "Globex administrator", sub: "A second organization: shows that tenants cannot see each other" },
  { email: "founder@new.example", title: "Founder, new organization", sub: "No organization yet: goes through onboarding" },
];
const DEMO_USERS = [...ROLES, ...OTHERS];

export default function Login() {
  const router = useRouter();
  const [email, setEmail] = useState(ROLES[0].email);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const { token } = await api<{ token: string }>("/auth/dev/login", {
        method: "POST",
        body: { email },
      });
      session.clear();
      session.setToken(token);
      const me = await api<Me>("/me", { token });
      if (me.memberships.length === 0) return router.push("/onboarding");
      session.setTenant(me.memberships[0].tenant_id);
      router.push("/overview");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  const more = OTHERS.some((o) => o.email === email);
  return (
    <main id="main" className="relative flex min-h-screen flex-col items-center justify-center px-5 py-10"
      style={{ background: "radial-gradient(60% 50% at 50% 0%, var(--accent-soft), transparent 70%), var(--bg)" }}>
      <div className="absolute right-5 top-5"><ThemeControl /></div>
      <Link href="/" className="flex items-center gap-2.5" aria-label="Escalyn landing page"><BrandMark className="h-9 w-9" /><span className="font-display text-3xl">Escalyn</span></Link>
      <h1 className="mt-8 text-center !text-5xl">Welcome back.</h1>
      <p className="mt-2 text-center text-slate-600">Your customer intelligence workspace.</p>
      <form onSubmit={submit} className="card mt-8 w-full max-w-md space-y-4 !rounded-3xl !p-6" aria-label="Choose a demo role">
        <div>
          <p className="eyebrow !text-slate-600">Demo workspace</p>
          <p className="mt-1 text-slate-700" id="role-h">Choose a role to explore Escalyn.</p>
        </div>
        <div role="radiogroup" aria-labelledby="role-h" className="space-y-2.5">
          {ROLES.map((r) => (
            <button key={r.email} type="button" role="radio" aria-checked={email === r.email} onClick={() => setEmail(r.email)}
              className="flex w-full items-center gap-3.5 rounded-2xl border px-4 py-3.5 text-left transition aria-checked:border-indigo-700 aria-checked:bg-indigo-50"
              style={{ borderColor: "var(--line)" }}>
              <Icon name={r.icon} className="h-5 w-5 text-indigo-700" />
              <span className="flex-1"><span className="block font-semibold">{r.title}</span><span className="block text-sm text-slate-600">{r.sub}</span></span>
              <span aria-hidden="true" className="grid h-5 w-5 place-items-center rounded-full border-2" style={{ borderColor: email === r.email ? "var(--accent)" : "var(--line-strong)" }}>
                {email === r.email && <span className="h-2.5 w-2.5 rounded-full" style={{ background: "var(--accent)" }} />}</span>
            </button>
          ))}
        </div>
        <details open={more} className="text-sm">
          <summary className="cursor-pointer font-medium text-slate-700">Other demo identities (another organization, new organization)</summary>
          <div className="mt-2 space-y-2" role="radiogroup" aria-label="Other demo identities">
            {OTHERS.map((r) => (
              <button key={r.email} type="button" role="radio" aria-checked={email === r.email} onClick={() => setEmail(r.email)}
                className="flex w-full items-center gap-3 rounded-xl border px-3.5 py-2.5 text-left aria-checked:border-indigo-700 aria-checked:bg-indigo-50" style={{ borderColor: "var(--line)" }}>
                <span className="flex-1"><span className="block font-semibold">{r.title}</span><span className="block text-xs text-slate-600">{r.sub}</span></span>
                <span aria-hidden="true" className="h-4 w-4 rounded-full border-2" style={{ borderColor: email === r.email ? "var(--accent)" : "var(--line-strong)", background: email === r.email ? "var(--accent)" : "transparent" }} />
              </button>
            ))}
          </div>
        </details>
        <p className="text-xs text-slate-600" aria-live="polite">Signing in as <strong>{email}</strong></p>
        {error && <p role="alert" className="error">{error}</p>}
        <button className="btn w-full !rounded-full !py-3 text-base" disabled={busy}>{busy ? "Signing in…" : "Enter workspace"}</button>
        <p className="flex items-center justify-center gap-1.5 text-sm text-slate-600"><Icon name="lock" className="h-4 w-4" />Local sandbox · No password required</p>
        <p className="text-center text-xs text-slate-600">Passwordless demo sign-in is for local development only and cannot be enabled in production.</p>
      </form>
      <p className="mt-6 text-sm text-slate-600">Beyond conversations. Intelligent resolutions.</p>
    </main>
  );
}
