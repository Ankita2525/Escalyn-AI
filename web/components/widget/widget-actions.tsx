import { Icon } from "@/components/icons";
import { customerActionStatus, type CustomerAction } from "@/lib/widget";

export function WidgetActions({ actions, busy, decide }: {
  actions: CustomerAction[];
  busy: boolean;
  decide: (action: CustomerAction, verb: "confirm" | "cancel") => void;
}) {
  if (!actions.length) return null;
  return (
    <section aria-label="Your requests" aria-live="polite" className="space-y-2">
      {actions.map((a) => (
        <article key={a.id} data-state={a.state}
          className={`rounded-2xl border border-l-4 bg-white p-3.5 text-sm shadow-sm ${a.state === "succeeded" && a.result?.verified ? "border-green-600" : a.state === "failed" || a.state === "unknown_outcome" ? "border-red-600" : a.state === "awaiting_approval" || a.state === "awaiting_confirmation" ? "border-amber-500" : "border-slate-300"}`}>
          <p className="text-[11px] font-bold uppercase tracking-wider text-slate-600">
            Sandbox request
          </p>
          <p className="mt-1 break-words text-[15px] font-semibold first-letter:uppercase">{a.summary}</p>
          <p className="mt-1.5 flex items-start gap-1.5 font-medium">
            <Icon name={a.state === "succeeded" && a.result?.verified ? "check" : a.state === "awaiting_approval" ? "shield" : a.state === "failed" || a.state === "unknown_outcome" ? "alert" : "clock"} className="mt-0.5 h-4 w-4" />
            <span>{customerActionStatus(a)}</span>
          </p>
          {a.state === "awaiting_approval" && <p className="mt-1 text-xs text-slate-600">A person has to review this before anything happens. You will see the result here.</p>}
          {a.params.reason === "damaged" && a.state === "awaiting_confirmation" && (
            <p className="mt-1 text-xs text-slate-600">
              Demo note: no photo is collected or checked here.
            </p>
          )}
          {a.state === "awaiting_confirmation" && (
            <div className="mt-2 flex gap-2">
              <button type="button" className="btn" disabled={busy}
                onClick={() => decide(a, "confirm")}>Confirm</button>
              <button type="button" className="btn-secondary" disabled={busy}
                onClick={() => decide(a, "cancel")}>Don&apos;t do this</button>
            </div>
          )}
        </article>
      ))}
    </section>
  );
}
