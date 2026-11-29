import { describe, expect, it } from "vitest";
import {
  aiStatusText, canResume, modelLabel, timeline, tokenLabel, type TraceEvent,
} from "../lib/agents";

const event = (id: number, at: number, duration_ms: number): TraceEvent => ({
  id, kind: "node", agent: "a", name: "n", status: "ok", duration_ms, tokens_in: null,
  tokens_out: null, attrs: {}, started_at: new Date(1_000_000 + at).toISOString(),
});

describe("agent helpers", () => {
  it("never shows unknown token usage as zero", () => {
    expect(tokenLabel(null, null)).toBe("not reported");
    expect(tokenLabel(0, 0)).toBe("0 in / 0 out");
    expect(tokenLabel(10, null)).toBe("10 in / ? out");
  });

  it("labels the mock model clearly", () => {
    const base = { provider: "mock", model: "rules" };
    expect(modelLabel({ ...base, simulated: true })).toContain("deterministic simulation");
    expect(modelLabel({ provider: "groq", model: "m", simulated: false })).toBe("groq: m");
  });

  it("keeps overlapping steps overlapping on the timeline", () => {
    const rows = timeline([event(2, 10, 80), event(1, 0, 100), event(3, 10, 90)]);
    expect(rows.map((r) => [r.event.id, r.offsetMs])).toEqual([[1, 0], [2, 10], [3, 10]]);
    expect(rows[1].left).toBe(10);
    expect(rows[1].width).toBe(80);
  });

  it("explains every non-reply and offers resume only for unfinished turns", () => {
    for (const status of ["handed_off", "human_owned", "suppressed", "interrupted"] as const) {
      expect(aiStatusText(status)).not.toBe("");
    }
    expect(canResume({ status: "interrupted" })).toBe(true);
    expect(canResume({ status: "completed" })).toBe(false);
  });
});
