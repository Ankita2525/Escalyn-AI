"use client";

import Link from "next/link";
import { Icon } from "@/components/icons";
import { EmptyState, PageHeader, Pill } from "@/components/ui";
import { useEffect, useState } from "react";
import {
  aiStatusText, modelLabel, type AgentInfo, type ChatMessage, type ConversationState,
  type PostedMessage, type Run,
} from "@/lib/agents";
import {
  customerCanDecide, DEMO_PROMPTS, type Action, type OutboxMessage, type Verification,
} from "@/lib/actions";
import { api, type Tenant } from "@/lib/api";
import { ActionCard } from "@/components/action-card";
import { FaultPanel } from "@/components/fault-panel";
import { StaffActionButtons } from "@/components/staff-action-buttons";
import { VerificationPanel } from "@/components/verification-panel";
import { useWorkspace } from "@/lib/workspace";

const EXAMPLES = [
  { label: "What is the return window?", text: "What is the return window?" },
  ...DEMO_PROMPTS,
  { label: "Talk to a human", text: "I want to talk to a human" },
];

// The open chat survives moving between dashboard pages (e.g. to Approvals and back), so the
// customer need not verify again. Memory only: a page reload forgets it. Keyed by staff login
// and tenant, so another login never inherits it.
const openChats = new Map<string, { customer: string; conversationId: string }>();

/** One chat, seen from both sides: the customer (left) and the staff controls (right). */
export default function ChatPlayground() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const chatKey = `${token}:${tenantId}`;
  const [info, setInfo] = useState<AgentInfo | null>(null);
  const [customer, setCustomer] = useState(() => openChats.get(chatKey)?.customer ?? "");
  const [conversationId, setConversationId] = useState(
    () => openChats.get(chatKey)?.conversationId ?? "",
  );
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [state, setState] = useState<ConversationState | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [draft, setDraft] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [verification, setVerification] = useState<Verification | null>(null);
  const [actions, setActions] = useState<Action[]>([]);
  const [staffActions, setStaffActions] = useState<Action[]>([]);
  // Bumped by "New conversation" so the panel drops the previous chat's code and messages.
  const [chatNumber, setChatNumber] = useState(0);

  useEffect(() => {
    api<AgentInfo>("/agent/info", { token, tenantId })
      .then(setInfo)
      .catch((e: Error) => setError(e.message));
  }, [token, tenantId]);

  // Reload the open chat once when coming back to this page.
  useEffect(() => {
    const open = openChats.get(chatKey);
    if (open) {
      refresh(open.customer, open.conversationId).catch((e: Error) => setError(e.message));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatKey]);

  async function startChat() {
    const tenant = await api<Tenant>("/tenant", { token, tenantId });
    const session = await api<{ token: string }>("/public/sessions", {
      method: "POST", body: { widget_public_key: tenant.widget_public_key },
    });
    const conversation = await api<{ id: string }>("/public/conversations", {
      method: "POST", token: session.token,
    });
    setCustomer(session.token);
    setConversationId(conversation.id);
    openChats.set(chatKey, { customer: session.token, conversationId: conversation.id });
    return { customerToken: session.token, id: conversation.id };
  }

  async function refresh(customerToken: string, id: string) {
    const [history, conversations, turns, mine, all, identity] = await Promise.all([
      api<ChatMessage[]>(`/public/conversations/${id}/messages`, { token: customerToken }),
      api<ConversationState[]>("/conversations", { token, tenantId }),
      api<Run[]>(`/runs?conversation_id=${id}`, { token, tenantId }),
      api<Action[]>(`/public/conversations/${id}/actions`, { token: customerToken }),
      api<Action[]>(`/actions?conversation_id=${id}`, { token, tenantId }),
      api<Verification>("/public/verify/status", { token: customerToken }),
    ]);
    setActions(mine);
    setStaffActions(all);
    setVerification(identity);
    setMessages(history);
    setState(conversations.find((c) => c.id === id) ?? null);
    setRuns(turns);
  }

  async function act(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
      // A refused decision usually means the state moved on: show the current one.
      if (customer) await refresh(customer, conversationId).catch(() => undefined);
    } finally {
      setBusy(false);
    }
  }

  const send = (e: React.FormEvent) => {
    e.preventDefault();
    const content = draft.trim();
    if (!content) return;
    void act(async () => {
      setNotice("");
      const chat = customer
        ? { customerToken: customer, id: conversationId }
        : await startChat();
      const result = await api<PostedMessage>(`/public/conversations/${chat.id}/messages`, {
        method: "POST", token: chat.customerToken, body: { content },
      });
      setDraft("");
      setNotice(aiStatusText(result.ai_status));
      await refresh(chat.customerToken, chat.id);
    });
  };

  const ownership = (action: "takeover" | "release") =>
    act(async () => {
      await api(`/conversations/${conversationId}/${action}`, { method: "POST", token, tenantId });
      setNotice("");
      await refresh(customer, conversationId);
    });

  const ensureChat = async () =>
    customer ? { customerToken: customer, id: conversationId } : startChat();

  const customerDecision = (action: Action, verb: "confirm" | "cancel") =>
    act(async () => {
      await api(`/public/actions/${action.id}/${verb}`, {
        method: "POST", token: customer,
        body: verb === "confirm" ? { params_hash: action.params_hash } : undefined,
      });
      await refresh(customer, conversationId);
    });

  const staffDecision = (path: string, body?: unknown) =>
    void act(async () => {
      await api(path, { method: "POST", token, tenantId, body });
      await refresh(customer, conversationId);
    });

  const reset = () => {
    openChats.delete(chatKey);
    setChatNumber((n) => n + 1);
    setVerification(null);
    setActions([]);
    setStaffActions([]);
    setCustomer("");
    setConversationId("");
    setMessages([]);
    setState(null);
    setRuns([]);
    setNotice("");
    setError("");
  };

  return (
    <div className="mx-auto max-w-[1500px]">
      <PageHeader eyebrow="AI intelligence" title="Chat playground">
        Test the assistant as a customer and watch it as staff. Policy answers use public documents only. Orders, refunds and tickets live in a{" "}
        <strong>SANDBOX</strong> commerce service: no real transaction happens. Nothing here is sent, verified or executed until you press the button yourself.
      </PageHeader>
      {info && (
        <div className={`card flex flex-wrap items-center gap-x-4 gap-y-2 text-sm ${info.simulated ? "border-amber-400 bg-amber-50" : ""}`}>
          <Pill tone={info.simulated ? "warn" : "brand"} icon={info.simulated ? "alert" : "check"}>{info.simulated ? "Simulated (mock model)" : "Real model"}</Pill>
          <span><strong>{modelLabel(info)}</strong></span>
          <Pill icon="branch">{info.mode}-agent mode</Pill>
          {info.simulated && <span className="text-amber-900">It matches keywords and can quote the wrong passage. Do not judge answer quality with it.</span>}
        </div>
      )}
      <div className="mt-4">
        <VerificationPanel key={chatNumber} verification={verification} busy={busy} ensureChat={ensureChat}
          act={act} onChange={setVerification}
          readInbox={() => api<OutboxMessage[]>("/sandbox/outbox", { token, tenantId })} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-[minmax(0,1fr)_26rem]">
        <section aria-label="Customer chat" className="card min-w-0">
          <ol aria-live="polite" className="max-h-[55vh] min-h-[12rem] space-y-3 overflow-y-auto pr-1">
            {messages.length === 0 && (
              <li><EmptyState icon="send" title="No conversation yet">Pick a scenario below or type as the customer. The message box is filled, never sent for you.</EmptyState></li>
            )}
            {messages.map((m) => (
              <li key={m.id} className={`max-w-[88%] rounded-2xl p-3.5 text-sm leading-relaxed ${
                m.role === "customer" ? "ml-auto rounded-br-md bg-indigo-50" : "rounded-bl-md border border-slate-200 bg-slate-100"}`}>
                <p className="text-xs font-semibold text-slate-600">{m.role}</p>
                {/* Untrusted text is rendered as plain text, never as HTML. */}
                <p className="whitespace-pre-wrap break-words">{m.content}</p>
                {!!m.citations?.length && (
                  <ol className="mt-2 space-y-1 border-t border-slate-300 pt-2 text-xs">
                    {m.citations.map((c) => (
                      <li key={c.ref}>
                        <span className="font-medium">
                          [{c.ref}] {c.document_title} (v{c.version})
                        </span>
                        {c.section_path && ` · ${c.section_path}`}
                        <blockquote className="text-slate-600">“{c.quote}”</blockquote>
                      </li>
                    ))}
                  </ol>
                )}
              </li>
            ))}
          </ol>
          {actions.length > 0 && (
            <section aria-label="Your sandbox actions" className="mt-4 space-y-2">
              <h2 className="text-sm font-semibold">Action history (customer view)</h2>
              {actions.map((a) => (
                <ActionCard key={a.id} action={a}>
                  {customerCanDecide(a) && (
                    <>
                      <button type="button" className="btn" disabled={busy}
                        onClick={() => void customerDecision(a, "confirm")}>
                        Confirm
                      </button>
                      <button type="button" className="btn-secondary" disabled={busy}
                        onClick={() => void customerDecision(a, "cancel")}>
                        Cancel request
                      </button>
                    </>
                  )}
                </ActionCard>
              ))}
            </section>
          )}
          {busy && <p role="status" className="mt-3 text-sm text-slate-600">Working…</p>}
          {notice && <p role="status" className="mt-3 text-sm text-amber-800">{notice}</p>}
          {error && <p role="alert" className="error mt-3">{error}</p>}
          <h2 className="mt-5 text-xs font-bold uppercase tracking-wider text-slate-600">Scenario shortcuts</h2>
          <p className="text-xs text-slate-600">Each one only fills the message box. Sending is a separate step.</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {EXAMPLES.map((example) => (
              <button key={example.label} type="button" onClick={() => setDraft(example.text)}
                className="rounded-full border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium hover:bg-slate-100">
                {example.label}
              </button>
            ))}
          </div>
          <form className="mt-3 flex gap-2" onSubmit={send}>
            <label className="sr-only" htmlFor="message">Customer message</label>
            <input id="message" className="input" maxLength={4000} value={draft}
              placeholder="Type as the customer" onChange={(e) => setDraft(e.target.value)} />
            <button className="btn inline-flex items-center gap-1.5 !rounded-full !px-5" disabled={busy || !draft.trim()}><Icon name="send" className="h-4 w-4" />Send</button>
          </form>
        </section>

        <div className="space-y-4">
        <aside aria-label="Staff controls" className="card space-y-3 text-sm">
          <h2 className="font-display text-xl">Staff context</h2>
          {state ? (
            <>
              <p>
                Owner: <strong>{state.owner_type === "ai" ? "AI" : "Person"}</strong> · status{" "}
                {state.status} · priority {state.priority} · version {state.version}
              </p>
              <button className="btn w-full" disabled={busy}
                onClick={() => ownership(state.owner_type === "ai" ? "takeover" : "release")}>
                {state.owner_type === "ai" ? "Take over" : "Release to AI"}
              </button>
              <button type="button" className="text-indigo-700 underline" onClick={reset}>
                New conversation
              </button>
              <button type="button" className="ml-4 text-indigo-700 underline" disabled={busy}
                onClick={() => void act(() => refresh(customer, conversationId))}>
                Refresh
              </button>
              {staffActions.length > 0 && (
                <>
                  <h3 className="font-semibold">Actions</h3>
                  {staffActions.map((a) => (
                    <ActionCard key={a.id} action={a}>
                      <StaffActionButtons action={a} role={membership.role} busy={busy}
                        run={staffDecision} />
                    </ActionCard>
                  ))}
                </>
              )}
              <h3 className="font-semibold">Recorded turns</h3>
              <ul className="space-y-1.5">
                {runs.map((r) => (
                  <li key={r.id}>
                    <Link className="font-semibold text-indigo-700 underline" href={`/traces?run=${r.id}`}>
                      {r.outcome ?? r.status}: open execution map
                    </Link>{" "}
                    <span className="text-slate-600">
                      {r.llm_calls} model calls · {r.latency_ms ?? "?"} ms
                    </span>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <p className="text-slate-600">No conversation yet. Ownership, actions and recorded turns appear here once one starts.</p>
          )}
        </aside>
        {membership.role === "admin" && <FaultPanel token={token} tenantId={tenantId} />}
        </div>
      </div>
    </div>
  );
}
