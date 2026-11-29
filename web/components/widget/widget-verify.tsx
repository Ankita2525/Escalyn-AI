"use client";

import { useState } from "react";

/** The customer's side of verification. It deliberately cannot read the code: only demo
 * staff can, in the dashboard, which stands in for the customer's email inbox. */
export function WidgetVerify({ busy, sandbox, start, complete, close }: {
  busy: boolean;
  sandbox: boolean;
  start: (email: string) => Promise<string | null>;
  complete: (code: string) => Promise<boolean>;
  close: () => void;
}) {
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState("");
  return (
    <section aria-label="Verify your identity"
      className="space-y-2.5 rounded-2xl border border-slate-300 bg-white p-3.5 text-sm shadow-sm">
      <div className="flex justify-between gap-2">
        <h2 className="font-semibold">Verify your identity</h2>
        <p className="sr-only">Step 1: enter your email. Step 2: enter the 6-digit code.</p>
        <button type="button" className="text-xs font-medium underline" onClick={close}>Close</button>
      </div>
      <form className="flex gap-2" onSubmit={(e) => {
        e.preventDefault();
        void start(email).then((message) => message && setSent(message));
      }}>
        <label className="sr-only" htmlFor="w-email">Email address</label>
        <input id="w-email" type="email" required autoComplete="email" className="input"
          placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)} />
        <button className="btn shrink-0" disabled={busy || !email}>Send code</button>
      </form>
      {sent && <p role="status" className="text-slate-600">{sent}</p>}
      {sent && sandbox && (
        <p className="rounded bg-amber-50 p-2 text-xs text-amber-900">
          SANDBOX: no real email is sent. The demo operator reads the code in the staff
          dashboard (Sandbox inbox).
        </p>
      )}
      <form className="flex gap-2" onSubmit={(e) => {
        e.preventDefault();
        void complete(code).then((ok) => ok && setCode(""));
      }}>
        <label className="sr-only" htmlFor="w-code">6-digit code</label>
        <input id="w-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6}
          className="input" placeholder="6-digit code" value={code}
          onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
        <button className="btn shrink-0" disabled={busy || code.length !== 6}>Verify</button>
      </form>
    </section>
  );
}
