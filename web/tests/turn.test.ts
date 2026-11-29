import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api";
import { composerBusy, sendWhenTurnFree } from "@/lib/turn";

const busy = () => new ApiError(409, "still replying", "turn_in_progress");
const sleep = async () => {};

function failing(errors: Error[]) {
  let calls = 0;
  return {
    attempt: async () => {
      calls += 1;
      const next = errors.shift();
      if (next) throw next;
    },
    calls: () => calls,
  };
}

describe("sending while the previous turn is still running", () => {
  it("waits and retries the turn conflict until it succeeds", async () => {
    const run = failing([busy(), busy()]);
    await expect(sendWhenTurnFree(run.attempt, { sleep })).resolves.toBe(true);
    expect(run.calls()).toBe(3);
  });

  it("never retries other conflicts or errors", async () => {
    for (const error of [
      new ApiError(409, "This message id was already used"),
      new ApiError(409, "This conversation is resolved. Start a new one."),
      new ApiError(429, "Too many messages"),
      new ApiError(500, "boom", "turn_in_progress"),
    ]) {
      const run = failing([error]);
      await expect(sendWhenTurnFree(run.attempt, { sleep })).rejects.toBe(error);
      expect(run.calls()).toBe(1);
    }
  });

  it("gives up after a bounded number of attempts", async () => {
    const run = failing([busy(), busy(), busy(), busy()]);
    await expect(sendWhenTurnFree(run.attempt, { sleep, delays: [1, 1] })).rejects.toThrow();
    expect(run.calls()).toBe(3);
  });

  it("stops if the chat was ended while waiting", async () => {
    const run = failing([busy()]);
    const sent = await sendWhenTurnFree(run.attempt, { sleep, stillWanted: () => false });
    expect(sent).toBe(false);
    expect(run.calls()).toBe(1);
  });

  it("locks the composer for the whole turn, but not while a person has the chat", () => {
    const idle = { sending: 0, assistantWorking: false, humanOwned: false };
    expect(composerBusy(idle)).toBe(false);
    expect(composerBusy({ ...idle, sending: 1 })).toBe(true);
    expect(composerBusy({ ...idle, assistantWorking: true })).toBe(true);
    expect(composerBusy({ ...idle, assistantWorking: true, humanOwned: true })).toBe(false);
  });
});
