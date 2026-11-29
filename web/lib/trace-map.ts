// Agent Intelligence Map: pure derivation from RECORDED trace events. Nothing here invents an
// event, a timing or a reason. A stage with no recorded events is "did not run in this turn".
import type { TraceEvent } from "./agents";

export type StageState = "verified" | "executed" | "rejected" | "failed" | "skipped";

export type MapNode = {
  id: string; label: string; sub: string; x: number; y: number; icon: string;
  /** Deterministic checks (rules, ownership, entailment) rather than model-driven agents. */
  check?: boolean; small?: boolean;
};
export type MapEdge = { from: string; to: string; kind?: "loop" | "direct" | "escalate" | "sub" };

// Mirrors backend/app/modules/agents/graph.py (guard -> supervisor -> specialists -> review ->
// synthesize -> output guard -> publish, with conditional escalation). The verifier and the
// policy engine run inside the knowledge and transaction agents and record under their own names.
export const MULTI_NODES: MapNode[] = [
  { id: "guard_input", label: "Input guard", sub: "rules", x: 70, y: 260, icon: "shield", check: true },
  { id: "supervisor", label: "Supervisor", sub: "routing", x: 220, y: 260, icon: "route" },
  { id: "knowledge", label: "Knowledge", sub: "retrieve · judge", x: 410, y: 125, icon: "book" },
  { id: "verifier", label: "Verifier", sub: "fact-check", x: 570, y: 125, icon: "shield", check: true, small: true },
  { id: "transaction", label: "Transaction", sub: "look up · propose", x: 410, y: 395, icon: "bolt" },
  { id: "policy-engine", label: "Policy engine", sub: "code decides", x: 570, y: 395, icon: "lock", check: true, small: true },
  { id: "review", label: "Review", sub: "merge results", x: 730, y: 260, icon: "eye", check: true },
  { id: "synthesize", label: "Synthesize", sub: "compose reply", x: 840, y: 260, icon: "sparkle" },
  { id: "output_guard", label: "Output guard", sub: "final checks", x: 950, y: 260, icon: "shield", check: true },
  { id: "publish", label: "Publish", sub: "ownership check", x: 1050, y: 260, icon: "send", check: true },
  { id: "escalation", label: "Escalation", sub: "hand to a person", x: 730, y: 455, icon: "user" },
];
export const MULTI_EDGES: MapEdge[] = [
  { from: "guard_input", to: "supervisor" }, { from: "supervisor", to: "knowledge" },
  { from: "supervisor", to: "transaction" }, { from: "knowledge", to: "review" },
  { from: "transaction", to: "review" }, { from: "review", to: "supervisor", kind: "loop" },
  { from: "supervisor", to: "synthesize", kind: "direct" }, { from: "review", to: "synthesize" },
  { from: "synthesize", to: "output_guard" }, { from: "output_guard", to: "publish" },
  { from: "knowledge", to: "verifier", kind: "sub" }, { from: "transaction", to: "policy-engine", kind: "sub" },
  { from: "guard_input", to: "escalation", kind: "escalate" }, { from: "supervisor", to: "escalation", kind: "escalate" },
  { from: "review", to: "escalation", kind: "escalate" }, { from: "synthesize", to: "escalation", kind: "escalate" },
  { from: "escalation", to: "output_guard" },
];
export const SINGLE_NODES: MapNode[] = [
  { id: "guard_input", label: "Input guard", sub: "rules", x: 90, y: 190, icon: "shield", check: true },
  { id: "single_agent", label: "Single agent", sub: "one model call", x: 300, y: 190, icon: "sparkle" },
  { id: "synthesize", label: "Synthesize", sub: "compose reply", x: 500, y: 190, icon: "sparkle" },
  { id: "output_guard", label: "Output guard", sub: "final checks", x: 690, y: 190, icon: "shield", check: true },
  { id: "publish", label: "Publish", sub: "ownership check", x: 860, y: 190, icon: "send", check: true },
  { id: "escalation", label: "Escalation", sub: "hand to a person", x: 500, y: 330, icon: "user" },
];
export const SINGLE_EDGES: MapEdge[] = [
  { from: "guard_input", to: "single_agent" }, { from: "single_agent", to: "synthesize" },
  { from: "synthesize", to: "output_guard" }, { from: "output_guard", to: "publish" },
  { from: "guard_input", to: "escalation", kind: "escalate" }, { from: "single_agent", to: "escalation", kind: "escalate" },
  { from: "escalation", to: "output_guard" },
];

/** Which node a recorded event belongs to. Guard rules are recorded under the agent "guard". */
export function nodeOf(e: Pick<TraceEvent, "agent" | "name">): string {
  if (e.agent === "guard") return e.name === "output_rules" ? "output_guard" : "guard_input";
  return e.agent;
}

const REJECT = new Set(["denied", "triggered", "refused", "stopped", "incomplete", "not_permitted"]);
const FAIL = new Set(["error", "failed", "unavailable", "invalid_arguments"]);
const PASS = new Set(["ok", "published", "created", "repaired", "kept_verified", "proposed"]);

export type Stage = {
  id: string; state: StageState; events: TraceEvent[]; retries: number;
  /** ms offsets from the first recorded event; null when no timing was recorded. */
  startMs: number | null; endMs: number | null; durationMs: number | null;
  llmCalls: number; toolCalls: number; tokensIn: number | null; tokensOut: number | null;
  runs: number;
};

export function stageOf(id: string, events: TraceEvent[], check: boolean, zero: number): Stage {
  const own = events.filter((e) => nodeOf(e) === id);
  if (own.length === 0) {
    return { id, state: "skipped", events: [], retries: 0, startMs: null, endMs: null, durationMs: null, llmCalls: 0, toolCalls: 0, tokensIn: null, tokensOut: null, runs: 0 };
  }
  const real = own.filter((e) => e.kind !== "retry");
  const failed = real.some((e) => e.kind === "error" || FAIL.has(e.status));
  const rejected = real.some((e) => REJECT.has(e.status));
  const clean = real.every((e) => PASS.has(e.status));
  const state: StageState = failed ? "failed" : rejected ? "rejected" : check && clean ? "verified" : "executed";
  const starts = own.map((e) => Date.parse(e.started_at)).filter((n) => Number.isFinite(n));
  const ends = own.map((e) => Date.parse(e.started_at) + (e.duration_ms ?? 0)).filter((n) => Number.isFinite(n));
  const sum = (k: "tokens_in" | "tokens_out") => {
    const vals = own.filter((e) => e.kind === "llm" && e[k] !== null).map((e) => e[k] as number);
    return vals.length ? vals.reduce((a, b) => a + b, 0) : null;
  };
  return {
    id, state, events: own, retries: own.filter((e) => e.kind === "retry").length,
    startMs: starts.length ? Math.min(...starts) - zero : null,
    endMs: ends.length ? Math.max(...ends) - zero : null,
    durationMs: starts.length && ends.length ? Math.max(...ends) - Math.min(...starts) : null,
    llmCalls: own.filter((e) => e.kind === "llm").length, toolCalls: own.filter((e) => e.kind === "tool").length,
    tokensIn: sum("tokens_in"), tokensOut: sum("tokens_out"),
    runs: own.filter((e) => e.kind === "node").length,
  };
}

export function buildStages(events: TraceEvent[], nodes: MapNode[]): { stages: Record<string, Stage>; totalMs: number | null } {
  const stamps = events.map((e) => Date.parse(e.started_at)).filter((n) => Number.isFinite(n));
  const zero = stamps.length ? Math.min(...stamps) : 0;
  const stages: Record<string, Stage> = {};
  for (const n of nodes) stages[n.id] = stageOf(n.id, events, !!n.check, zero);
  const ends = events.map((e) => Date.parse(e.started_at) + (e.duration_ms ?? 0)).filter((n) => Number.isFinite(n));
  return { stages, totalMs: stamps.length && ends.length ? Math.max(...ends) - zero : null };
}

/** An edge is drawn as "taken" only where the recorded events prove both ends ran. Escalation
 * entries are never attributed to a particular source: the record does not say which one routed. */
export function edgeTaken(edge: MapEdge, stages: Record<string, Stage>): boolean {
  const a = stages[edge.from], b = stages[edge.to];
  if (!a || !b || a.state === "skipped" || b.state === "skipped") return false;
  if (edge.kind === "loop") return a.runs > 0 && stages.supervisor.runs > 1;
  if (edge.kind === "direct") return stages.knowledge?.state === "skipped" && stages.transaction?.state === "skipped";
  if (edge.kind === "escalate") return false;
  return true;
}

export const STATE_WORD: Record<StageState, string> = {
  verified: "Verified", executed: "Executed", rejected: "Rejected / flagged", failed: "Failed", skipped: "Did not run",
};
