"use client";

import { recoveryOptions, staffCanApprove, type Action } from "@/lib/actions";
import type { Role } from "@/lib/api";

const RECOVERY = {
  reconcile: "Check what happened",
  retry: "Retry with the same key",
  resume: "Resume workflow",
} as const;

export function StaffActionButtons({ action, role, busy, run }: {
  action: Action; role: Role; busy: boolean;
  run: (path: string, body?: unknown) => void;
}) {
  // Approve and reject send back the hash of the parameters shown on this card.
  const decide = (verb: "approve" | "reject") =>
    run(`/actions/${action.id}/${verb}`, { params_hash: action.params_hash });
  return (
    <>
      {staffCanApprove(action, role) && (
        <>
          <button type="button" className="btn" disabled={busy} onClick={() => decide("approve")}>
            Approve
          </button>
          <button type="button" className="btn-secondary" disabled={busy}
            onClick={() => decide("reject")}>
            Reject
          </button>
        </>
      )}
      {action.state === "awaiting_approval" && !staffCanApprove(action, role) && (
        <p className="text-xs text-slate-600">Only a manager or admin can decide.</p>
      )}
      {recoveryOptions(action, role).map((option) => (
        <button key={option} type="button" className="btn-secondary" disabled={busy}
          onClick={() => run(`/actions/${action.id}/${option}`)}>
          {RECOVERY[option]}
        </button>
      ))}
    </>
  );
}
