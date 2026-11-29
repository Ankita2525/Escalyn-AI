"use client";

import { useState } from "react";
import type { OutboxMessage, Verification } from "@/lib/actions";
import { api } from "@/lib/api";

/** The customer's side of SANDBOX one-time-code verification. */
export function VerificationPanel({ verification, busy, ensureChat, act, onChange, readInbox }: {
  verification: Verification | null;
  busy: boolean;
  ensureChat: () => Promise<{ customerToken: string; id: string }>;
  act: (work: () => Promise<void>) => Promise<void>;
  onChange: (verification: Verification) => void;
  readInbox: () => Promise<OutboxMessage[]>;
}) {
  const [email, setEmail] = useState("alice@example.com");
  const [code, setCode] = useState("");
  const [hint, setHint] = useState("");
  const [inbox, setInbox] = useState<OutboxMessage | null>(null);

  if (verification?.verified) {
    return (
      <p className="card border-green-600 bg-green-50 text-sm">
        Verified customer: <strong>{verification.name}</strong> ({verification.email}). SANDBOX
        identity.
      </p>
    );
  }
  const start = (e: React.FormEvent) => {
    e.preventDefault();
    void act(async () => {
      const chat = await ensureChat();
      const res = await api<{ message: string }>("/public/verify/start", {
        method: "POST", token: chat.customerToken, body: { email },
      });
      setHint(res.message);
      setInbox(null);
    });
  };
  const complete = (e: React.FormEvent) => {
    e.preventDefault();
    void act(async () => {
      const chat = await ensureChat();
      await api("/public/verify/complete", {
        method: "POST", token: chat.customerToken, body: { code },
      });
      setCode("");
      onChange(await api<Verification>("/public/verify/status", { token: chat.customerToken }));
    });
  };
  return (
    <section aria-label="Customer verification" className="card space-y-3 text-sm">
      <h2 className="font-semibold">Verify the customer (sandbox)</h2>
      <form onSubmit={start} className="flex flex-wrap gap-2">
        <label className="sr-only" htmlFor="verify-email">Customer email</label>
        <input id="verify-email" type="email" className="input max-w-xs" value={email}
          onChange={(e) => setEmail(e.target.value)} />
        <button className="btn" disabled={busy || !email}>Send code</button>
      </form>
      {hint && <p role="status" className="text-slate-600">{hint}</p>}
      {hint && (
        <div>
          <button type="button" className="text-indigo-700 underline" onClick={() => void act(
            async () => {
              const found = (await readInbox()).find((m) => m.recipient === email);
              setInbox(found ?? null);
              if (!found) setHint("No message in the sandbox inbox for that address.");
            })}>
            Open the sandbox inbox (staff demo tool, stands in for email)
          </button>
          {inbox && <p className="mt-1 rounded bg-slate-100 p-2">{inbox.body}</p>}
        </div>
      )}
      <form onSubmit={complete} className="flex flex-wrap gap-2">
        <label className="sr-only" htmlFor="verify-code">One-time code</label>
        <input id="verify-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6}
          placeholder="6-digit code" className="input max-w-40" value={code}
          onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
        <button className="btn" disabled={busy || code.length !== 6}>Verify</button>
      </form>
    </section>
  );
}
