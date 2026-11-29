import { describe, expect, it } from "vitest";
import { timelineSteps, type Action } from "@/lib/actions";

const base = { requires_confirmation: true, requires_approval: true, confirmed_at: null,
  approved_at: null, result: null } as const;
const status = (a: Partial<Action> & Pick<Action, "state">) =>
  Object.fromEntries(timelineSteps({ ...base, ...a } as Action).map((s) => [s.key, s.status]));

describe("timelineSteps (derived only from recorded state)", () => {
  it("awaiting approval: nothing past approval is shown as done", () => {
    expect(status({ state: "awaiting_approval", confirmed_at: "t" })).toEqual({
      proposed: "done", confirmed: "done", approval: "current", executed: "pending", verified: "pending" });
  });
  it("never shows approved or executed before the backend says so", () => {
    const s = status({ state: "awaiting_confirmation" });
    expect(s.approval).toBe("pending"); expect(s.executed).toBe("pending"); expect(s.verified).toBe("pending");
  });
  it("verified only when the result was re-read and matched", () => {
    const done = { state: "succeeded", confirmed_at: "t", approved_at: "t" } as const;
    expect(status({ ...done, result: { verified: false } }).verified).toBe("pending");
    expect(status({ ...done, result: { verified: true } }).verified).toBe("done");
  });
  it("a rejection stops the line at the step that did not happen", () => {
    expect(status({ state: "rejected", confirmed_at: "t" }).approval).toBe("stopped");
  });
  it("skips approval for actions that do not need it", () => {
    const keys = timelineSteps({ ...base, requires_approval: false, state: "awaiting_confirmation" } as Action).map((s) => s.key);
    expect(keys).toEqual(["proposed", "confirmed", "executed", "verified"]);
  });
  it("failed and unknown outcomes are stopped, not done", () => {
    expect(status({ state: "failed", confirmed_at: "t", approved_at: "t" }).executed).toBe("stopped");
    expect(status({ state: "unknown_outcome", confirmed_at: "t", approved_at: "t" }).executed).toBe("stopped");
  });
});
