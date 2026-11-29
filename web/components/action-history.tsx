import type { ActionDetail, Decision } from "@/lib/actions";

export function DecisionList({ decisions }: { decisions: Decision[] }) {
  return (
    <ul className="space-y-1 text-xs">
      {decisions.map((d, i) => (
        <li key={i}>
          <span className={d.passed ? "text-green-700" : "text-red-700"}>
            {d.passed ? "passed" : "denied"}
          </span>{" "}
          {d.stage} · {d.operation} · {d.check_name}
          {typeof d.detail.code === "string" && ` (${d.detail.code})`}
        </li>
      ))}
    </ul>
  );
}

export function ActionHistory({ detail }: { detail: ActionDetail }) {
  return (
    <>
      <h3 className="mt-3 font-semibold">State changes</h3>
      <ol className="space-y-1 text-xs">
        {detail.transitions.map((t, i) => (
          <li key={i}>
            {new Date(t.created_at).toLocaleTimeString()} · {t.from_state ?? "new"} →{" "}
            <strong>{t.to_state}</strong> by {t.actor_type}
            {t.reason && ` (${t.reason})`}
          </li>
        ))}
      </ol>
      <h3 className="mt-3 font-semibold">Policy decisions</h3>
      <DecisionList decisions={detail.decisions} />
    </>
  );
}
