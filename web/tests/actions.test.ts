import { describe, expect, it } from "vitest";
import {
  customerCanDecide, recoveryOptions, staffCanApprove, stateLabel, stateTone,
  type ActionState,
} from "../lib/actions";

const ALL: ActionState[] = [
  "proposed", "awaiting_confirmation", "awaiting_approval", "authorized", "executing",
  "succeeded", "failed", "rejected", "unknown_outcome",
];

describe("action helpers", () => {
  it("only calls a success verified when the record was re-read", () => {
    expect(stateLabel({ state: "succeeded", result: { verified: true, resource_ref: "RF-1" } }))
      .toBe("Verified: RF-1");
    expect(stateLabel({ state: "succeeded", result: null })).toContain("not verified");
    for (const state of ALL.filter((s) => s !== "succeeded")) {
      expect(stateLabel({ state, result: { verified: true } })).not.toMatch(/verified|success/i);
    }
  });

  it("never styles an uncertain or pending action as success", () => {
    expect(ALL.filter((s) => stateTone(s) === "good")).toEqual(["succeeded"]);
    expect(stateTone("unknown_outcome")).toBe("warn");
  });

  it("offers confirm only while a confirmation is awaited", () => {
    expect(ALL.filter((state) => customerCanDecide({ state }))).toEqual(["awaiting_confirmation"]);
  });

  it("offers approval and recovery only to managers and admins", () => {
    for (const state of ALL) {
      expect(staffCanApprove({ state }, "operator")).toBe(false);
      expect(recoveryOptions({ state }, "operator")).toEqual([]);
    }
    expect(staffCanApprove({ state: "awaiting_approval" }, "manager")).toBe(true);
    expect(recoveryOptions({ state: "unknown_outcome" }, "admin")).toEqual(["reconcile", "retry"]);
    expect(recoveryOptions({ state: "succeeded" }, "admin")).toEqual([]);
  });
});
