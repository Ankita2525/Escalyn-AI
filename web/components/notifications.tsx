"use client";

import Link from "next/link";
import { useCallback, useState } from "react";
import { Icon } from "@/components/icons";
import { api } from "@/lib/api";
import { useLiveData, useLiveStatus } from "@/lib/live";
import { NOTIFICATION_TEXT, type Notification } from "@/lib/support";
import { useWorkspace } from "@/lib/workspace";

/** Live connection state, always written out (the dot only repeats it). */
export function LiveStatus() {
  const status = useLiveStatus();
  return (
    <p role="status" className="hidden items-center gap-1.5 text-xs text-slate-600 sm:flex">
      <span aria-hidden="true"
        className={`inline-block h-2 w-2 rounded-full ${status === "live" ? "bg-green-600" : "bg-amber-500"}`} />
      {status === "live" ? "Live updates on" : "Live updates reconnecting…"}
    </p>
  );
}

/** Notification bell with a dropdown list. Same data and behaviour as before. */
export function Notifications() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [data, setData] = useState<{ unread: number; items: Notification[] } | null>(null);
  const refresh = useLiveData(
    useCallback(
      async () => setData(await api("/notifications", { token, tenantId })),
      [token, tenantId],
    ),
    (e) => e.type === "notification.created",
  );
  const markRead = (ids: string[]) =>
    api("/notifications/read", { method: "POST", token, tenantId, body: { ids } })
      .then(refresh)
      .catch(() => {});
  const unread = data?.items.filter((n) => !n.read).map((n) => n.id) ?? [];

  return (
    <details className="relative text-sm">
      <summary aria-label={data?.unread ? `Notifications, ${data.unread} unread` : "Notifications"}
        className="flex h-9 cursor-pointer list-none items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-2.5 hover:bg-slate-100 [&::-webkit-details-marker]:hidden">
        <Icon name="bell" className="h-4 w-4" />
        <span className="hidden sm:inline">Notifications</span>
        {!!data?.unread && (
          <span aria-hidden="true" className="rounded-full bg-red-700 px-1.5 text-xs font-semibold text-white">
            {data.unread > 99 ? "99+" : data.unread}
          </span>
        )}
      </summary>
      <div className="absolute right-0 z-30 mt-2 w-80 max-w-[85vw] rounded-xl border border-slate-200 bg-white p-2 shadow-xl"
        style={{ boxShadow: "var(--shadow-2)" }}>
        <div className="flex items-center justify-between px-2 py-1">
          <p className="text-xs font-bold uppercase tracking-wider text-slate-600">Notifications</p>
          {unread.length > 0 && (
            <button type="button" className="text-xs font-medium text-indigo-700 underline"
              onClick={() => void markRead(unread)}>
              Mark shown as read
            </button>
          )}
        </div>
        <div className="max-h-80 space-y-1 overflow-y-auto">
          {data?.items.length === 0 && <p className="px-2 py-3 text-xs text-slate-600">None yet.</p>}
          {data?.items.map((n) => (
            <Link key={n.id} href={`/inbox?c=${n.conversation_id}`}
              onClick={() => !n.read && void markRead([n.id])}
              className={`block rounded-lg px-2 py-2 text-xs hover:bg-slate-100 ${n.read ? "text-slate-600" : "bg-indigo-50 font-medium"}`}>
              {NOTIFICATION_TEXT[n.kind]}
              <span className="block font-normal text-slate-600">
                {n.customer_name ?? "Unverified visitor"} ·{" "}
                {new Date(n.created_at).toLocaleTimeString()}
              </span>
            </Link>
          ))}
        </div>
      </div>
    </details>
  );
}
