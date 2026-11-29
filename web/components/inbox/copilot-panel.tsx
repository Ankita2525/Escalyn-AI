"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { draftToReply, type Copilot } from "@/lib/support";
import { useWorkspace } from "@/lib/workspace";

export function CopilotPanel({ conversationId, version, canUse, onUse }: {
  conversationId: string;
  version: number;
  canUse: boolean;
  onUse: (text: string, draftId: string) => void;
}) {
  const { token, membership } = useWorkspace();
  const [result, setResult] = useState<Copilot | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ask = async () => {
    setBusy(true);
    setError("");
    try {
      setResult(await api<Copilot>(`/inbox/${conversationId}/copilot`, {
        method: "POST", token, tenantId: membership.tenant_id,
      }));
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };
  return (
    <section aria-label="Copilot" className="card border-dashed border-indigo-300 text-sm">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-semibold">Copilot</h3>
        <button type="button" className="btn-secondary" disabled={busy} onClick={() => void ask()}>
          {busy ? "Working…" : result ? "Refresh" : "Suggest"}
        </button>
      </div>
      <p className="mt-1 text-xs text-slate-600">
        Suggestions only. It cannot send messages or run actions.
      </p>
      {error && <p role="alert" className="error mt-2">{error}</p>}
      {result && (
        <div className="mt-2 space-y-2">
          {result.simulated && (
            <p className="text-xs text-amber-800">Mock model (deterministic simulation).</p>
          )}
          {result.conversation_version !== version && (
            <p role="status" className="rounded bg-amber-100 p-2 text-xs">
              The conversation changed since this was written. Refresh before using it.
            </p>
          )}
          <p><strong>Summary:</strong> {result.summary}</p>
          <p>
            <strong>Intent:</strong> {result.intent} · suggested priority{" "}
            {result.suggested_priority}
          </p>
          {result.next_steps.length > 0 && (
            <div>
              <strong>Next steps (from records)</strong>
              <ul className="list-disc pl-4">
                {result.next_steps.map((s) => <li key={s}>{s}</li>)}
              </ul>
            </div>
          )}
          <p className="text-xs text-slate-600">AI suggestion: {result.model_next_step}</p>

          <div className="rounded border border-slate-300 p-2">
            <strong>Draft reply (public sources only)</strong>
            {result.suggested_reply ? (
              <>
                <p className="mt-1 whitespace-pre-wrap break-words">{result.suggested_reply}</p>
                <ul className="mt-1 text-xs text-slate-600">
                  {result.reply_citations.map((c) => (
                    <li key={c.ref}>
                      [{c.ref}] {c.document_title} v{c.version}: <q>{c.quote}</q>
                    </li>
                  ))}
                </ul>
                <button type="button" className="btn mt-2" disabled={!canUse}
                  onClick={() => onUse(draftToReply(result.suggested_reply), result.id)}>
                  Put in reply box to edit
                </button>
              </>
            ) : (
              <p className="mt-1 text-slate-600">
                No grounded answer in public documents. Write the reply yourself.
              </p>
            )}
          </div>

          {result.internal_evidence.length > 0 && (
            <div className="rounded border-2 border-dashed border-red-500 bg-red-50 p-2">
              <strong>Internal only · do not share with the customer</strong>
              <ul className="mt-1 space-y-1 text-xs">
                {result.internal_evidence.map((e, i) => (
                  <li key={i} className="break-words">
                    {e.document_title} · {e.section_path}: {e.snippet}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {result.problems.length > 0 && (
            <p className="text-xs text-amber-800">
              Partly unavailable: {result.problems.join(", ")}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
