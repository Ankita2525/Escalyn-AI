import { timelineSteps, type Action, type StepStatus } from "@/lib/actions";

const MARK: Record<StepStatus, string> = { done: "✓", current: "●", pending: "", stopped: "✕" };
const WORD: Record<StepStatus, string> = {
  done: "Done", current: "In progress", pending: "Not yet", stopped: "Stopped",
};
const NODE: Record<StepStatus, string> = {
  done: "border-green-600 bg-green-600 text-white",
  current: "border-amber-500 bg-amber-50 text-amber-900",
  pending: "border-slate-300 bg-white text-slate-500",
  stopped: "border-red-600 bg-red-600 text-white",
};
const TEXT: Record<StepStatus, string> = {
  done: "text-green-800", current: "text-amber-900", pending: "text-slate-600", stopped: "text-red-800",
};
const time = (v: string | null | undefined) =>
  v ? new Date(v).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : null;

/** Transaction lifecycle as a connected timeline, derived only from the recorded action state.
 * Each step is written out in words and carries the recorded time where the record has one, so
 * status never depends on colour alone and nothing is shown ahead of the backend. */
export function ActionTimeline({ action, layout = "vertical" }: { action: Action; layout?: "vertical" | "horizontal" }) {
  const steps = timelineSteps(action);
  const stamp: Record<string, string | null> = {
    proposed: time(action.created_at), confirmed: time(action.confirmed_at), approval: time(action.approved_at),
  };
  const horizontal = layout === "horizontal";
  return (
    <ol aria-label="Transaction progress" className={horizontal ? "mt-3 grid grid-flow-col auto-cols-fr gap-1" : "mt-3 space-y-0"}>
      {steps.map((step, i) => {
        const last = i === steps.length - 1;
        const at = stamp[step.key];
        return (
          <li key={step.key} aria-current={step.status === "current" ? "step" : undefined}
            className={horizontal ? "relative flex flex-col items-center text-center" : "relative flex gap-3 pb-3 last:pb-0"}>
            {!last && (
              <span aria-hidden="true" className={horizontal
                ? `absolute left-1/2 top-3 h-0.5 w-full ${step.status === "done" ? "bg-green-600" : "bg-slate-300"}`
                : `absolute left-3 top-6 -ml-px h-full w-0.5 ${step.status === "done" ? "bg-green-600" : "bg-slate-300"}`} />
            )}
            <span aria-hidden="true" className={`z-10 grid h-6 w-6 shrink-0 place-items-center rounded-full border-2 text-[11px] font-bold ${NODE[step.status]}`}>
              {MARK[step.status]}
            </span>
            <span className={horizontal ? "mt-1.5 text-xs" : "min-w-0 text-sm"}>
              <span className="block font-semibold text-slate-900">{step.label}</span>
              <span className={`block text-xs font-medium ${TEXT[step.status]}`}>
                {WORD[step.status]}{step.status === "done" && at ? ` · ${at}` : ""}
              </span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
