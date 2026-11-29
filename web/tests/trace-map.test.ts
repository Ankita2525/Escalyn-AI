import { describe, expect, it } from "vitest";
import type { TraceEvent } from "@/lib/agents";
import { buildStages, edgeTaken, MULTI_EDGES, MULTI_NODES, nodeOf } from "@/lib/trace-map";

let id = 0;
const ev = (agent: string, name: string, status = "ok", kind = "node", at = 0, ms = 5, extra: Partial<TraceEvent> = {}): TraceEvent => ({
  id: ++id, kind, agent, name, status, started_at: new Date(1_700_000_000_000 + at).toISOString(),
  duration_ms: ms, tokens_in: null, tokens_out: null, attrs: {}, ...extra,
});

describe("Agent Intelligence Map derivation", () => {
  it("maps guard rules to the input and output guard nodes", () => {
    expect(nodeOf({ agent: "guard", name: "input_rules" })).toBe("guard_input");
    expect(nodeOf({ agent: "guard", name: "output_rules" })).toBe("output_guard");
    expect(nodeOf({ agent: "verifier", name: "entailment" })).toBe("verifier");
  });
  it("a stage with no recorded events did not run (nothing is inferred)", () => {
    const { stages } = buildStages([ev("supervisor", "supervisor")], MULTI_NODES);
    expect(stages.transaction.state).toBe("skipped");
    expect(stages.transaction.durationMs).toBeNull();
  });
  it("separates executed, verified, rejected and failed", () => {
    const events = [
      ev("supervisor", "supervisor"), ev("guard", "input_rules", "triggered", "policy"),
      ev("verifier", "entailment", "ok", "policy"), ev("publish", "ownership_and_version_check", "published", "policy"),
      ev("transaction", "track_order", "unavailable", "tool"),
    ];
    const { stages } = buildStages(events, MULTI_NODES);
    expect(stages.supervisor.state).toBe("executed");
    expect(stages.guard_input.state).toBe("rejected");
    expect(stages.verifier.state).toBe("verified");
    expect(stages.publish.state).toBe("verified");
    expect(stages.transaction.state).toBe("failed");
  });
  it("a rate-limit retry followed by success is executed, with the retry counted", () => {
    const { stages } = buildStages([ev("knowledge", "rate_limited", "retrying", "retry"), ev("knowledge", "KnowledgeAssessment", "ok", "llm"), ev("knowledge", "knowledge")], MULTI_NODES);
    expect(stages.knowledge.state).toBe("executed");
    expect(stages.knowledge.retries).toBe(1);
  });
  it("overlapping specialists keep their recorded time ranges and unknown tokens stay unknown", () => {
    const { stages, totalMs } = buildStages([
      ev("knowledge", "knowledge", "ok", "node", 100, 800), ev("transaction", "transaction", "ok", "node", 110, 500),
      ev("knowledge", "KnowledgeAssessment", "ok", "llm", 120, 600, { tokens_in: 10, tokens_out: null }),
    ], MULTI_NODES);
    expect(stages.knowledge.startMs).toBe(0);
    expect(stages.transaction.startMs).toBe(10);
    expect(stages.transaction.endMs! < stages.knowledge.endMs!).toBe(true);
    expect(stages.knowledge.tokensIn).toBe(10);
    expect(stages.transaction.tokensIn).toBeNull();
    expect(totalMs).toBe(800);
  });
  it("edges are taken only when both ends ran; escalation sources are never attributed", () => {
    const { stages } = buildStages([ev("supervisor", "supervisor"), ev("knowledge", "knowledge"), ev("escalation", "escalation")], MULTI_NODES);
    const e = (a: string, b: string) => MULTI_EDGES.find((x) => x.from === a && x.to === b)!;
    expect(edgeTaken(e("supervisor", "knowledge"), stages)).toBe(true);
    expect(edgeTaken(e("supervisor", "transaction"), stages)).toBe(false);
    expect(edgeTaken(e("supervisor", "escalation"), stages)).toBe(false);
  });
});
