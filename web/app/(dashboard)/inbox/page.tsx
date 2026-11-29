"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { Icon } from "@/components/icons";
import { EmptyState, Pill } from "@/components/ui";
import { ConversationView } from "@/components/inbox/conversation-view";
import { api } from "@/lib/api";
import { useLiveData } from "@/lib/live";
import { customerLabel, ownerLabel, PRIORITIES, VIEWS, type InboxItem } from "@/lib/support";
import { useWorkspace } from "@/lib/workspace";

function Inbox() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const params = useSearchParams();
  const selected = params.get("c");
  const router = useRouter();
  const [view, setView] = useState(() => {
    const v = params.get("view");
    return VIEWS.some(([value]) => value === v) ? (v as string) : "open";
  });
  const [priority, setPriority] = useState("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<InboxItem[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);

  const refresh = useLiveData(
    useCallback(async () => {
      const params = new URLSearchParams({ view });
      if (priority) params.set("priority", priority);
      if (query) params.set("q", query);
      try {
        setItems(await api<InboxItem[]>(`/inbox?${params}`, { token, tenantId }));
        setError("");
      } catch (e) {
        setError((e as Error).message);
      }
    }, [view, priority, query, token, tenantId]),
  );
  // Opening a conversation marks it read, which is not a broadcast event.
  useEffect(() => {
    const timer = setTimeout(refresh, 500);
    return () => clearTimeout(timer);
  }, [selected, refresh]);

  return (
    <div className="mx-auto flex max-w-[1700px] flex-col xl:h-[calc(100dvh-7.5rem)] xl:min-h-[30rem]">
      {/* The page itself never scrolls at xl: the header is one short row and each panel scrolls only if its content overflows. */}
      <header className="mb-3 flex items-baseline gap-3">
        <h1 className="!text-3xl">Inbox</h1>
        <p className="eyebrow">Customer operations</p>
      </header>
      {error && <p role="alert" className="error mb-2">{error}</p>}
      <div className="grid min-h-0 grid-cols-1 gap-4 lg:grid-cols-[19rem_minmax(0,1fr)] xl:flex-1 xl:grid-cols-[19rem_minmax(0,1fr)_22rem] xl:grid-rows-[minmax(0,1fr)]">
        <section aria-label="Conversation list" className="card relative flex min-h-0 min-w-0 flex-col !p-0 xl:overflow-hidden">
          <div className="space-y-2 border-b border-slate-200 p-3">
            <label className="relative block text-xs text-slate-600">
              <span className="sr-only">Search customer or message</span>
              <Icon name="search" className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
              <input type="search" className="input !pl-8" maxLength={100} value={search}
                placeholder="Search customer or message" onChange={(e) => setSearch(e.target.value)} />
            </label>
            <div className="flex gap-2">
              <label className="min-w-0 flex-1 text-xs text-slate-600">
                Show
                <select className="input mt-1" value={view} onChange={(e) => setView(e.target.value)}>
                  {VIEWS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </label>
              <label className="w-24 text-xs text-slate-600">
                Priority
                <select className="input mt-1" value={priority}
                  onChange={(e) => setPriority(e.target.value)}>
                  <option value="">Any</option>
                  {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
                </select>
              </label>
            </div>
          </div>
          <ul aria-label="Conversations" className="relative max-h-[60vh] flex-1 divide-y divide-slate-200 overflow-y-auto xl:max-h-none">
            {items === null && <li className="p-4 text-sm text-slate-600">Loading…</li>}
            {items?.length === 0 && (
              <li className="p-4"><EmptyState icon="inbox" title="No conversations match">Try another view or clear the search.</EmptyState></li>
            )}
            {items?.map((item) => (
              <li key={item.id}>
                <button type="button" aria-current={item.id === selected ? "true" : undefined}
                  onClick={() => router.replace(`/inbox?c=${item.id}`, { scroll: false })}
                  className="flex w-full gap-3 border-l-[3px] border-transparent p-3 text-left text-sm hover:bg-slate-100 aria-[current=true]:border-indigo-700 aria-[current=true]:bg-indigo-50">
                  <span aria-hidden="true" className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-slate-100 text-xs font-bold text-slate-700">
                    {customerLabel(item).slice(0, 2).toUpperCase()}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-baseline justify-between gap-2">
                      <strong className="truncate">{customerLabel(item)}</strong>
                      <time className="shrink-0 text-xs text-slate-600" dateTime={item.last_message_at}>
                        {new Date(item.last_message_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                      </time>
                    </span>
                    <span className="block truncate text-slate-600">{item.last_message}</span>
                    <span className="mt-1.5 flex flex-wrap items-center gap-1">
                      <Pill icon={item.owner_type === "ai" ? "sparkle" : "user"}>{ownerLabel(item)}</Pill>
                      {item.status === "escalated" && <Pill tone="warn" icon="alert">Escalated</Pill>}
                      {item.priority !== "normal" && <Pill>{item.priority}</Pill>}
                      {item.pending_approvals > 0 && <Pill tone="warn" icon="shield">Approval pending</Pill>}
                      {item.problem_actions > 0 && <Pill tone="bad" icon="alert">Outcome unknown</Pill>}
                      {item.unread > 0 && item.id !== selected && (
                        <span className="ml-auto rounded-full bg-indigo-700 px-2 text-xs font-semibold text-white">
                          {item.unread}<span className="sr-only"> unread</span>
                        </span>
                      )}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
        {selected
          ? <ConversationView key={selected} id={selected} />
          : (
            <div className="card grid place-items-center xl:col-span-2">
              <EmptyState icon="inbox" title="Choose a conversation">
                Select a conversation to see the transcript, the customer&apos;s verification and ownership, and any
                action waiting on a decision. Nothing is shown about a customer until you open their conversation.
              </EmptyState>
            </div>
          )}
      </div>
    </div>
  );
}

export default function InboxPage() {
  return (
    <Suspense fallback={<p className="text-sm text-slate-600">Loading…</p>}>
      <Inbox />
    </Suspense>
  );
}
