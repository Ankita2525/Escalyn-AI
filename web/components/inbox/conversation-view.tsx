"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ActionCard } from "@/components/action-card";
import { Icon } from "@/components/icons";
import { MessageList } from "@/components/chat/message-list";
import { StaffActionButtons } from "@/components/staff-action-buttons";
import { api, ApiError } from "@/lib/api";
import { useLiveData } from "@/lib/live";
import {
  allowed, customerLabel, ownerLabel, PRIORITIES, replyBlocker,
  type Assignee, type ConversationDetail,
} from "@/lib/support";
import { useWorkspace } from "@/lib/workspace";
import { CopilotPanel } from "./copilot-panel";
import { RelatedOrders } from "./related-orders";

type Outgoing = { content: string; clientId: string; draftId: string | null };

export function ConversationView({ id }: { id: string }) {
  const { token, membership, me } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [people, setPeople] = useState<Assignee[]>([]);
  const [reply, setReply] = useState("");
  const [accountData, setAccountData] = useState(false);
  const [draftId, setDraftId] = useState<string | null>(null);
  const [internal, setInternal] = useState<{ message: string; item: Outgoing } | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const attempt = useRef<Outgoing | null>(null);
  const read = useRef("");
  const log = useRef<HTMLDivElement>(null);

  const refresh = useLiveData(
    useCallback(async () => {
      try {
        setDetail(await api<ConversationDetail>(`/inbox/${id}`, { token, tenantId }));
      } catch (e) {
        setError((e as Error).message);
      }
    }, [id, token, tenantId]),
    (e) => e.conversation_id === id,
  );

  useEffect(() => {
    api<Assignee[]>("/assignees", { token, tenantId }).then(setPeople).catch(() => {});
  }, [token, tenantId]);

  // Opening a conversation (and each new message while it is open) marks it read.
  const last = detail?.messages.at(-1)?.id;
  useEffect(() => {
    if (!last || read.current === last) return;
    read.current = last;
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
    api(`/inbox/${id}/read`, { method: "POST", token, tenantId, body: { message_id: last } })
      .catch(() => {});
  }, [last, id, token, tenantId]);

  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
    }
    refresh();
    setBusy(false);
  };
  const post = (path: string, body?: unknown, method = "POST") =>
    act(() => api(path, { method, token, tenantId, body }));

  const send = async (item: Outgoing, acknowledge = false) => {
    setBusy(true);
    setError("");
    try {
      await api(`/inbox/${id}/messages`, {
        method: "POST", token, tenantId,
        body: {
          content: item.content, client_id: item.clientId,
          contains_account_data: accountData, acknowledge_internal: acknowledge,
          copilot_draft_id: item.draftId,
        },
      });
      attempt.current = null;
      setReply("");
      setDraftId(null);
      setInternal(null);
      setAccountData(false);
    } catch (e) {
      const message = (e as Error).message;
      if (e instanceof ApiError && message.startsWith("INTERNAL_CONTENT:")) {
        setInternal({ message: message.slice("INTERNAL_CONTENT:".length), item });
      } else setError(message);
    }
    refresh();
    setBusy(false);
  };

  if (!detail) {
    return (
      <div className="card xl:col-span-2">
        {error
          ? <p role="alert" className="error">{error}</p>
          : <p className="text-sm text-slate-600">Loading conversation…</p>}
      </div>
    );
  }
  const c = detail.conversation;
  const can = allowed(c, me.id, membership.role);
  const blocker = replyBlocker(c, me.id);
  const base = `/conversations/${id}`;

  return (
    <>
      <section aria-label="Transcript" className="card relative flex min-h-0 min-w-0 flex-col !p-0 xl:overflow-hidden">
        <header className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-200 p-4">
          <div className="flex items-center gap-3">
            <span aria-hidden="true" className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-indigo-50 text-sm font-bold text-indigo-700"
              style={{ border: "1px solid var(--accent-line)" }}>{customerLabel(c).slice(0, 2).toUpperCase()}</span>
            <div>
              <h2 className="font-display text-xl leading-tight">{customerLabel(c)}</h2>
              <p className="text-xs text-slate-600">
                {c.verified ? "✓ Verified (sandbox)" : "Not currently verified"} · {ownerLabel(c)}
              </p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {can.takeover && (
              <button className="btn" disabled={busy}
                onClick={() => void post(`${base}/takeover`)}>Take over</button>
            )}
            {can.release && (
              <button className="btn-secondary" disabled={busy}
                onClick={() => void post(`${base}/release`)}>Release to AI</button>
            )}
            {can.resolve && (
              <button className="btn-secondary" disabled={busy}
                onClick={() => void post(`${base}/resolve`)}>Resolve</button>
            )}
            {can.reopen && (
              <button className="btn" disabled={busy}
                onClick={() => void post(`${base}/reopen`)}>Reopen</button>
            )}
          </div>
        </header>
        <div className="flex flex-wrap gap-3 border-b border-slate-200 bg-slate-100 px-4 py-2 text-xs">
          <label>
            Priority
            <select className="input mt-1 w-32" value={c.priority} disabled={busy}
              onChange={(e) =>
                void post(`${base}/priority`, { priority: e.target.value }, "PATCH")}>
              {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
            </select>
          </label>
          {can.assignOthers && (
            <label>
              Assigned to
              <select className="input mt-1 w-48" value={c.owner_user_id ?? ""} disabled={busy}
                onChange={(e) =>
                  void post(`${base}/assign`, { user_id: e.target.value || null })}>
                <option value="" disabled={c.owner_type === "ai"}>
                  {c.owner_type === "ai" ? "AI-owned" : "Unassigned queue"}
                </option>
                {people.map((p) => (
                  <option key={p.user_id} value={p.user_id}>{p.name} ({p.role})</option>
                ))}
              </select>
            </label>
          )}
        </div>
        {error && <p role="alert" className="error px-4 pt-2">{error}</p>}
        <div ref={log} role="log" aria-label="Messages"
          className="max-h-[60vh] min-h-[14rem] flex-1 overflow-y-auto p-4 xl:max-h-none">
          <MessageList messages={detail.messages} view="staff" />
        </div>
        <form className="border-t border-slate-200 bg-white p-4" onSubmit={(e) => {
          e.preventDefault();
          const content = reply.trim();
          if (!content) return;
          // A retry of the same text reuses its id, so it can never be sent twice.
          if (attempt.current?.content !== content) {
            attempt.current = { content, clientId: crypto.randomUUID(), draftId };
          }
          void send(attempt.current);
        }}>
          <label htmlFor="reply" className="text-sm font-medium">
            Reply to customer <span className="font-normal text-slate-600">(they see this)</span>
          </label>
          <textarea id="reply" rows={3} maxLength={4000} className="input mt-1"
            value={reply} disabled={!!blocker}
            onChange={(e) => {
              setReply(e.target.value);
              setInternal(null);
            }}
            placeholder={blocker || "Write your reply"} />
          {blocker && <p className="mt-1 text-xs text-slate-600">{blocker}</p>}
          {internal && (
            <div role="alert" className="mt-2 rounded border border-red-600 bg-red-50 p-2 text-sm">
              <p>{internal.message}</p>
              <button type="button" className="btn-secondary mt-2" disabled={busy}
                onClick={() => void send(internal.item, true)}>
                I may share this. Send anyway (recorded in the audit log)
              </button>
            </div>
          )}
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
            <label className="text-xs text-slate-600">
              <input type="checkbox" className="mr-1" checked={accountData}
                onChange={(e) => setAccountData(e.target.checked)} />
              Contains account details (withhold from the AI later)
            </label>
            <button className="btn" disabled={busy || !!blocker || !reply.trim()}>
              Send reply
            </button>
          </div>
        </form>
      </section>

      <aside aria-label="Customer context and actions" className="relative min-h-0 min-w-0 space-y-3 xl:overflow-y-auto xl:pr-1">
        <section aria-label="Customer" className="card text-sm">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-600">Customer</h3>
          <p className="mt-2 font-semibold">{customerLabel(c)}</p>
          <p className="break-all text-slate-600">{c.customer_email ?? "No email on record"}</p>
          <dl className="mt-3 space-y-1.5 border-t border-slate-200 pt-3">
            <div className="flex justify-between gap-2"><dt className="text-slate-600">Identity</dt><dd className="font-medium">{c.verified ? "✓ Verified (sandbox)" : "Not verified"}</dd></div>
            <div className="flex justify-between gap-2"><dt className="text-slate-600">Owner</dt><dd className="font-medium">{ownerLabel(c)}</dd></div>
            <div className="flex justify-between gap-2"><dt className="text-slate-600">Status</dt><dd className="font-medium">{c.status}</dd></div>
            <div className="flex justify-between gap-2"><dt className="text-slate-600">Priority</dt><dd className="font-medium">{c.priority}</dd></div>
          </dl>
        </section>
        <CopilotPanel key={id} conversationId={id} version={detail.version}
          canUse={!blocker}
          onUse={(text, draft) => {
            setReply(text);
            setDraftId(draft);
            document.getElementById("reply")?.focus();
          }} />

        <section aria-label="Internal notes" className="card border-amber-400 bg-amber-50 text-sm">
          <h3 className="flex items-center gap-1.5 font-semibold"><Icon name="lock" className="h-3.5 w-3.5" />Internal notes · never shown to customers</h3>
          <ul className="mt-2 space-y-2">
            {detail.notes.map((n) => (
              <li key={n.id}>
                <p className="whitespace-pre-wrap break-words">{n.content}</p>
                <p className="text-xs text-slate-600">
                  {n.author_name} · {new Date(n.created_at).toLocaleString()}
                </p>
              </li>
            ))}
          </ul>
          <form className="mt-2" onSubmit={(e) => {
            e.preventDefault();
            void act(async () => {
              await api(`/inbox/${id}/notes`, {
                method: "POST", token, tenantId, body: { content: note },
              });
              setNote("");
            });
          }}>
            <label className="sr-only" htmlFor="note">New internal note</label>
            <textarea id="note" rows={2} maxLength={4000} className="input" value={note}
              placeholder="Add a private note" onChange={(e) => setNote(e.target.value)} />
            <button className="btn-secondary mt-2" disabled={busy || !note.trim()}>
              Add note
            </button>
          </form>
        </section>

        <section aria-label="Actions" className="card text-sm">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-600">Actions and approvals</h3>
          {detail.actions.length === 0 && <p className="mt-1 text-slate-600">No actions.</p>}
          <div className="mt-2 space-y-2">
            {detail.actions.map((a) => (
              <ActionCard key={a.id} action={a}>
                <StaffActionButtons action={a} role={membership.role} busy={busy}
                  run={(path, body) => void post(path, body)} />
                <Link href="/approvals" className="text-indigo-700 underline">Approvals</Link>
              </ActionCard>
            ))}
          </div>
        </section>

        <RelatedOrders key={`${id}:${detail.actions.map((a) => a.state).join()}:${last}`} id={id} />

        {detail.handoffs.length > 0 && (
          <section aria-label="Handoff summary" className="card text-sm">
            <h3 className="font-semibold">Handoff summary</h3>
            {detail.handoffs.slice(0, 1).map((h) => (
              <div key={h.id} className="mt-1 space-y-1">
                <p>{h.summary.customer_issue}</p>
                <p className="text-xs text-slate-600">
                  {h.reason.replaceAll("_", " ")} · {h.category} · {h.priority} ·{" "}
                  {h.accepted_by_name ? `accepted by ${h.accepted_by_name}` : "not yet accepted"}
                </p>
                {h.summary.suggested_next_step && (
                  <p>Next step: {h.summary.suggested_next_step}</p>
                )}
                {!!h.summary.action_history?.length && (
                  <ul className="list-disc pl-4 text-xs">
                    {h.summary.action_history.map((line) => <li key={line}>{line}</li>)}
                  </ul>
                )}
              </div>
            ))}
          </section>
        )}

        <section aria-label="Traces" className="card text-sm">
          <h3 className="font-semibold">AI traces</h3>
          {detail.runs.length === 0 && <p className="mt-1 text-slate-600">No AI turns.</p>}
          <ul className="mt-1">
            {detail.runs.slice(0, 5).map((r) => (
              <li key={r.id}>
                <Link className="text-indigo-700 underline" href={`/traces?run=${r.id}`}>
                  {new Date(r.created_at).toLocaleTimeString()} · {r.outcome ?? r.status}
                </Link>
              </li>
            ))}
          </ul>
          {detail.suppressed.length > 0 && (
            <details className="mt-2 text-xs">
              <summary>Held-back AI drafts (never sent)</summary>
              {detail.suppressed.map((s) => (
                <p key={s.created_at} className="mt-1 break-words">
                  {s.suppressed_reason.replaceAll("_", " ")}: {s.content}
                </p>
              ))}
            </details>
          )}
        </section>
      </aside>
    </>
  );
}
