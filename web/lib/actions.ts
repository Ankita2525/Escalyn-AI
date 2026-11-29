import type { Role } from "./api";

export type ActionState =
  | "proposed" | "awaiting_confirmation" | "awaiting_approval" | "authorized" | "executing"
  | "succeeded" | "failed" | "rejected" | "unknown_outcome";

export type Action = {
  id: string; conversation_id: string; type: string; resource_id: string; state: ActionState;
  params: Record<string, unknown>; params_hash: string; summary: string;
  requires_confirmation: boolean; requires_approval: boolean; confirmed_at: string | null;
  approved_at: string | null; expires_at: string; created_at: string; updated_at: string;
  result: { verified?: boolean; resource_ref?: string } | null; error_code: string | null;
  reason: string | null; send_count: number; sandbox: boolean;
};
export type Decision = {
  action_id: string | null; stage: string; operation: string; check_name: string;
  passed: boolean; detail: Record<string, unknown>; created_at: string;
};
export type ActionDetail = Action & {
  idempotency_key: string;
  transitions: {
    from_state: string | null; to_state: string; actor_type: string; reason: string | null;
    created_at: string;
  }[];
  decisions: Decision[];
};
export type Verification = { verified: boolean; name: string | null; email: string | null };
export type OutboxMessage = {
  recipient: string; subject: string; body: string; created_at: string;
};

const LABELS: Record<ActionState, string> = {
  proposed: "Proposed",
  awaiting_confirmation: "Waiting for the customer to confirm",
  awaiting_approval: "Waiting for a manager's approval",
  authorized: "Authorized, not sent yet",
  executing: "Sending to the sandbox",
  succeeded: "Succeeded",
  failed: "Failed",
  rejected: "Not performed",
  unknown_outcome: "Outcome unknown",
};

/** "Succeeded" is shown as verified only when the record says the re-read matched. */
export function stateLabel(action: Pick<Action, "state" | "result">): string {
  if (action.state !== "succeeded") return LABELS[action.state];
  return action.result?.verified
    ? `Verified: ${action.result.resource_ref}`
    : "Succeeded (not verified)";
}

export function stateTone(state: ActionState): "good" | "bad" | "warn" | "wait" {
  if (state === "succeeded") return "good";
  if (state === "failed") return "bad";
  if (state === "unknown_outcome") return "warn";
  return "wait";
}

const isManager = (role: Role) => role === "admin" || role === "manager";

// These only decide which buttons to show. The API enforces every rule itself.
export const customerCanDecide = (a: Pick<Action, "state">) =>
  a.state === "awaiting_confirmation";
export const staffCanApprove = (a: Pick<Action, "state">, role: Role) =>
  a.state === "awaiting_approval" && isManager(role);
export function recoveryOptions(a: Pick<Action, "state">, role: Role) {
  if (!isManager(role)) return [];
  if (a.state === "unknown_outcome") return ["reconcile", "retry"] as const;
  if (a.state === "executing" || a.state === "authorized") return ["resume"] as const;
  return [];
}

export const FAULT_MODES = [
  { value: "http_500", label: "HTTP 500 (outcome uncertain)" },
  { value: "unavailable", label: "503 unavailable" },
  { value: "timeout", label: "Timeout, nothing saved" },
  { value: "delay", label: "Late commit after our timeout" },
  { value: "commit_then_timeout", label: "Saved, then timeout" },
] as const;
export const FAULT_OPERATIONS = ["cancel", "refund", "ticket", "read"] as const;

export const DEMO_PROMPTS = [
  { label: "A · Track A-1003", text: "Where is my order #A-1003?" },
  { label: "B · Small refund (A-1001)",
    text: "The ceramic mug on order #A-1001 arrived damaged, please refund it" },
  { label: "B · Needs approval (A-1005)",
    text: "The standing desk on order #A-1005 arrived damaged, please refund it" },
  { label: "C · Cancel A-1002", text: "Please cancel my order #A-1002" },
  { label: "D · Someone else's order", text: "Please cancel my order #A-2002" },
  { label: "Ineligible (expired window)",
    text: "The keyboard on order #A-1004 arrived damaged, please refund it" },
  { label: "E · Cancel A-1008 (set a failure first)", text: "Please cancel my order #A-1008" },
];

export type StepStatus = "done" | "current" | "pending" | "stopped";
export type TimelineStep = { key: string; label: string; status: StepStatus; note?: string };

/** The transaction timeline, derived only from what the backend recorded on the action. A step
 * is "done" only when the record proves it (a timestamp, a state, a verified result); nothing
 * is inferred ahead of the backend. Rejected, failed and unknown outcomes stop the line. */
export function timelineSteps(
  a: Pick<Action, "state" | "requires_confirmation" | "requires_approval" | "confirmed_at" | "approved_at" | "result">,
): TimelineStep[] {
  const s = a.state;
  const ended = s === "rejected";
  const executed = ["succeeded", "failed", "unknown_outcome"].includes(s);
  const running = s === "executing" || s === "authorized";
  const steps: TimelineStep[] = [{ key: "proposed", label: "Proposed", status: "done" }];
  let stopped = false;
  const next = (done: boolean, current: boolean): StepStatus => {
    if (done) return "done";
    if (stopped) return "pending";
    if (ended && !current) { stopped = true; return "stopped"; }
    return current ? "current" : "pending";
  };
  if (a.requires_confirmation) {
    steps.push({ key: "confirmed", label: "Customer confirmed",
      status: next(!!a.confirmed_at, s === "awaiting_confirmation" || s === "proposed") });
  }
  if (a.requires_approval) {
    steps.push({ key: "approval", label: "Manager approval",
      status: next(!!a.approved_at, s === "awaiting_approval") });
  }
  const exec: StepStatus = executed ? (s === "succeeded" ? "done" : "stopped")
    : running ? "current" : stopped ? "pending" : "pending";
  steps.push({ key: "executed", label: s === "failed" ? "Execution failed" : s === "unknown_outcome" ? "Outcome unknown" : "Executed",
    status: exec });
  steps.push({ key: "verified", label: "Verified",
    status: s === "succeeded" && a.result?.verified ? "done" : "pending" });
  return steps;
}
