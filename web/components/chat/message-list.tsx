import { speaker, type ThreadMessage } from "@/lib/chat";

const STYLES: Record<string, string> = {
  // AI: neutral card with a champagne edge. Person (staff): green edge. Customer: plain sunken.
  ai: "border-slate-300 border-l-4 border-l-indigo-400 bg-white",
  operator: "border-emerald-600 border-l-4 bg-emerald-50",
  customer: "border-slate-300 bg-slate-100",
};

/** Message text, document titles and quotes are untrusted. React renders them as text;
 * nothing here may use dangerouslySetInnerHTML or turn content into links. */
export function MessageList({ messages, view, extra }: {
  messages: ThreadMessage[];
  view: "customer" | "staff";
  /** Optional controls under a message (the widget's Listen button). */
  extra?: (m: ThreadMessage) => React.ReactNode;
}) {
  const mine = view === "customer" ? "customer" : "operator";
  if (view === "customer") return <CustomerThread messages={messages} extra={extra} />;
  return (
    <ol className="space-y-3">
      {messages.map((m) =>
        m.role === "system" ? (
          <li key={m.id} className="text-center text-xs text-slate-600">{m.content}</li>
        ) : (
          <li key={m.id} className={m.role === mine ? "ml-8" : "mr-8"}>
            <p className="text-xs font-medium text-slate-600">
              {speaker(m.role, view, m.author_name)}
              {view === "staff" && (
                <time className="ml-2 font-normal" dateTime={m.created_at}>
                  {new Date(m.created_at).toLocaleTimeString()}
                </time>
              )}
            </p>
            <div className={`mt-0.5 rounded-lg border p-2.5 text-sm leading-relaxed ${STYLES[m.role] ?? ""}`}>
              <p className="whitespace-pre-wrap break-words">{m.content}</p>
              {m.role === "ai" && m.simulated_turn && (
                <p className="mt-1 text-xs font-medium text-amber-900">Simulated answer (mock model)</p>
              )}
              {extra?.(m)}
              {!!m.citations?.length && (
                <details className="mt-2 text-xs text-slate-700">
                  <summary className="cursor-pointer">
                    {m.citations.length === 1 ? "1 source" : `${m.citations.length} sources`}
                  </summary>
                  <ul className="mt-1 space-y-1">
                    {m.citations.map((c) => (
                      <li key={c.ref} className="break-words">
                        [{c.ref}] {c.document_title} v{c.version}
                        {c.section_path ? ` · ${c.section_path}` : ""}
                        <q className="mt-0.5 block text-slate-600">{c.quote}</q>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
          </li>
        ),
      )}
    </ol>
  );
}

/** The customer's side: conversation bubbles in the shop's brand colour (CSS variables set by the
 * widget), with sources as compact chips. Same untrusted-text rules as above. */
function CustomerThread({ messages, extra }: { messages: ThreadMessage[]; extra?: (m: ThreadMessage) => React.ReactNode }) {
  return (
    <ol className="space-y-3.5">
      {messages.map((m) =>
        m.role === "system" ? (
          <li key={m.id} className="text-center text-xs text-slate-600">{m.content}</li>
        ) : (
          <li key={m.id} className={m.role === "customer" ? "flex flex-col items-end" : "flex flex-col items-start"}>
            <p className="px-1 text-[11px] font-semibold text-slate-600">{speaker(m.role, "customer", m.author_name)}</p>
            <div className={`mt-0.5 max-w-[88%] rounded-2xl px-3.5 py-2.5 text-[15px] leading-relaxed ${
              m.role === "customer" ? "rounded-br-md" : m.role === "operator" ? "rounded-bl-md border border-green-600 bg-green-50" : "rounded-bl-md border border-slate-200 bg-white"}`}
              style={m.role === "customer" ? { background: "var(--w-brand, var(--accent))", color: "var(--w-brand-ink, #fff)" } : undefined}>
              <p className="whitespace-pre-wrap break-words">{m.content}</p>
              {m.role === "ai" && m.simulated_turn && (
                <p className="mt-1 text-xs font-medium text-amber-900">Simulated answer (mock model)</p>
              )}
              {extra?.(m)}
              {!!m.citations?.length && (
                <details className="mt-2 text-xs text-slate-700">
                  <summary className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-slate-300 px-2 py-0.5 font-medium">
                    {m.citations.length === 1 ? "1 source" : `${m.citations.length} sources`}
                  </summary>
                  <ul className="mt-1.5 space-y-1.5">
                    {m.citations.map((c) => (
                      <li key={c.ref} className="break-words rounded-lg border border-slate-200 bg-slate-50 p-2">
                        <strong>[{c.ref}] {c.document_title}</strong> v{c.version}
                        {c.section_path ? ` · ${c.section_path}` : ""}
                        <q className="mt-0.5 block text-slate-600">{c.quote}</q>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
          </li>
        ),
      )}
    </ol>
  );
}
