"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { dollars, type OrderLookup } from "@/lib/support";
import { useWorkspace } from "@/lib/workspace";

export function RelatedOrders({ id }: { id: string }) {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [orders, setOrders] = useState<OrderLookup[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<OrderLookup[]>(`/inbox/${id}/orders`, { token, tenantId })
      .then(setOrders)
      .catch((e: Error) => setError(e.message));
  }, [id, token, tenantId]);
  return (
    <section aria-label="Related orders" className="card text-sm">
      <h3 className="font-semibold">Related orders (SANDBOX)</h3>
      {error && <p role="alert" className="error">{error}</p>}
      {orders?.length === 0 && (
        <p className="mt-1 text-slate-600">None. Orders show once the customer is linked.</p>
      )}
      <ul className="mt-1 space-y-2">
        {orders?.map((o) => (
          <li key={o.order_ref}>
            <strong>{o.order_ref}</strong>{" "}
            {o.order
              ? `${o.order.status} · ${dollars(o.order.total_cents, o.order.currency)}` +
                (o.order.refunded_cents
                  ? ` · refunded ${dollars(o.order.refunded_cents, o.order.currency)}`
                  : "")
              : o.problem}
            {o.order && (
              <span className="block text-xs text-slate-600">
                {o.order.items.map((i) => `${i.quantity}× ${i.name}`).join(", ")}
              </span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
