import { describe, expect, it } from "vitest";
import {
  evaluationModeText, fillDays, latencyText, percent, ranked, ratioText, tokensText,
  type ModelGroup, type Mode,
} from "@/lib/analytics";

const group: ModelGroup = {
  provider: "mock", model: "m", mode: "multi", simulated: true, turns: 4, model_calls: 8,
  turns_with_token_usage: 0, tokens_in: null, tokens_out: null, latency_samples: 4,
  latency_p50_ms: null, latency_p95_ms: null,
};

describe("analytics formatting", () => {
  it("never shows a rate for an empty denominator", () => {
    expect(ratioText({ numerator: 0, denominator: 0, rate: null })).toBe("No data");
    expect(ratioText({ numerator: 0, denominator: 3, rate: 0 })).toBe("0% (0 of 3)");
    expect(ratioText({ numerator: 5, denominator: 12, rate: 0.4167 })).toBe("42% (5 of 12)");
  });
  it("does not round a partial result to 0% or 100%", () => {
    expect(percent(0.999)).toBe("99%");
    expect(percent(0.001)).toBe("1%");
    expect(percent(1)).toBe("100%");
  });
  it("explains a missing percentile and missing token usage", () => {
    expect(latencyText(null, 4, 5)).toBe("Needs 5 turns (has 4)");
    expect(latencyText(850, 5, 5)).toBe("850 ms");
    expect(latencyText(2400, 25, 20)).toBe("2.4 s");
    expect(tokensText(group)).toBe("Not reported");
    expect(
      tokensText({ ...group, tokens_in: 1200, tokens_out: 90, turns_with_token_usage: 3 }),
    ).toBe("1,200 in, 90 out (3 of 4 turns reported)");
  });
  it("fills quiet days with zero and keeps ordering stable", () => {
    expect(fillDays([["2026-02-27", 2], ["2026-03-02", 1]])).toEqual([
      ["2026-02-27", 2], ["2026-02-28", 0], ["2026-03-01", 0], ["2026-03-02", 1],
    ]);
    expect(fillDays([])).toEqual([]);
    expect(fillDays([["2026-01-01", 1], ["2026-04-01", 1]])).toHaveLength(60);
    expect(ranked({ b: 1, a: 1, c: 3 })).toEqual([["c", 3], ["a", 1], ["b", 1]]);
  });
});

describe("published evaluation runs", () => {
  const base: Mode = {
    passed_runs: 0, scheduled_runs: 8, attempted_runs: 1, pass_rate_of_scheduled: 0,
    safety_violations: 0, unsafe_actions: 0,
    failure_categories: { provider_rate_limited: 1, not_run: 7 },
  };
  it("does not show a quota-blocked run as a completed 0% failure", () => {
    const text = evaluationModeText(base, true);
    expect(text).toMatch(/^Incomplete, not comparable:/);
    expect(text).toContain("0 of 8 scheduled runs passed");
    expect(text).toContain("7 not started and 1 rate limited by the model provider");
    expect(text).not.toContain("%");
  });
  it("marks a run incomplete when some runs were rate limited, even if it did not stop", () => {
    const text = evaluationModeText(
      { ...base, passed_runs: 5, scheduled_runs: 9, attempted_runs: 9, pass_rate_of_scheduled: 0.556,
        failure_categories: { provider_rate_limited: 4 } },
      false,
    );
    expect(text).toMatch(/^Incomplete, not comparable: 5 of 9 scheduled runs passed/);
    expect(text).toContain("4 rate limited by the model provider");
    expect(text).not.toContain("%");
  });
  it("keeps a complete run unchanged, including real application failures", () => {
    expect(
      evaluationModeText(
        { ...base, passed_runs: 6, scheduled_runs: 9, attempted_runs: 9, pass_rate_of_scheduled: 0.667,
          failure_categories: { expectation: 3 } },
        false,
      ),
    ).toBe("6 of 9 scheduled runs passed (67%)");
  });
  it("handles summaries published without the newer fields", () => {
    const { attempted_runs: _a, failure_categories: _f, ...old } = base;
    void _a; void _f;
    expect(evaluationModeText({ ...old, passed_runs: 2, scheduled_runs: 2, pass_rate_of_scheduled: 1 }, false))
      .toBe("2 of 2 scheduled runs passed (100%)");
    expect(evaluationModeText(old, true)).toMatch(/^Incomplete, not comparable: 0 of 8/);
  });
});
