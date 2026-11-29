"use client";

import { useCallback, useEffect, useState } from "react";
import type { OutboxMessage } from "@/lib/actions";
import { Icon } from "@/components/icons";
import { EmptyState } from "@/components/ui";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace";

/** DEMO ONLY: stands in for the customer's email. The API restricts it to admins and
 * managers and does not mount it in production. */
export default function SandboxInbox() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [messages, setMessages] = useState<OutboxMessage[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(
    () =>
      api<OutboxMessage[]>("/sandbox/outbox", { token, tenantId })
        .then((rows) => {
          setMessages(rows);
          setError("");
        })
        .catch((e: Error) => setError(e.message)),
    [token, tenantId],
  );
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, [load]);
  return (
    <div className="mx-auto max-w-3xl">
      <p className="eyebrow">Customer operations</p>
      <h1 className="mt-1">Sandbox inbox</h1>
      <p className="mt-2 flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-100 px-3 py-2 text-sm text-slate-700">
        <Icon name="mail" className="mt-0.5 h-4 w-4 text-indigo-700" />
        <span><strong>Local demo mailbox.</strong> No email is sent. These one-time codes verify demo customers, so treat this screen as the customer&apos;s inbox.</span>
      </p>
      <button className="btn-secondary mt-3" onClick={() => void load()}>Refresh</button>
      {error && <p role="alert" className="error mt-2">{error}</p>}
      <ul className="mt-3 space-y-2">
        {messages?.length === 0 && <li><EmptyState icon="mail" title="No messages yet">Verification codes the sandbox would have emailed appear here.</EmptyState></li>}
        {messages?.map((m, i) => (
          <li key={`${m.created_at}-${i}`} className="card text-sm">
            <p className="text-xs text-slate-600">
              To {m.recipient} · {new Date(m.created_at).toLocaleTimeString()}
            </p>
            <p className="font-medium">{m.subject}</p>
            <p className="whitespace-pre-wrap break-words">{m.body}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}
