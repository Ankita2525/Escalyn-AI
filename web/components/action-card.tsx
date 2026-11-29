import { ActionTimeline } from "@/components/action-timeline";
import { stateLabel, stateTone, type Action } from "@/lib/actions";

const TONES = {
  good: "border-green-600 bg-green-50",
  bad: "border-red-600 bg-red-50",
  warn: "border-amber-500 bg-amber-50",
  wait: "border-slate-300 bg-white",
};

export function ActionCard({ action, children, wide }: { action: Action; children?: React.ReactNode; wide?: boolean }) {
  return (
    <article className={`rounded-xl border p-3 text-sm ${TONES[stateTone(action.state)]}`}>
      <p className="text-xs font-semibold uppercase tracking-wide text-slate-600">
        Sandbox action · {action.type.replaceAll("_", " ")}
      </p>
      {/* Untrusted text is rendered as plain text, never as HTML. */}
      <p className="mt-1 break-words font-medium first-letter:uppercase">{action.summary}</p>
      <ActionTimeline action={action} layout={wide ? "horizontal" : "vertical"} />
      <p className="mt-2 font-medium">{stateLabel(action)}</p>
      {action.reason && <p className="text-slate-600">Reason: {action.reason}</p>}
      <p className="mt-1 text-xs text-slate-600">
        {action.requires_confirmation ? "Needs confirmation" : "No confirmation needed"}
        {action.requires_approval && " and manager approval"} · sent {action.send_count} time(s)
      </p>
      {children && <div className="mt-2 flex flex-wrap gap-2">{children}</div>}
    </article>
  );
}
