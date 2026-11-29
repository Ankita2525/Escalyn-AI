import { ApiError } from "@/lib/api";

/** Waits between attempts. Together they outlast the server's 90 s turn lease. */
export const TURN_RETRY_DELAYS = [1000, 2000, 4000, 8000, 15000, 15000, 15000, 15000, 20000];

/**
 * Send a message, waiting if the assistant is still answering the previous one. Only the
 * `turn_in_progress` conflict is retried: the server stored nothing, and the caller reuses
 * the same client_id. Every other error is thrown at once.
 */
export async function sendWhenTurnFree(
  attempt: () => Promise<unknown>,
  {
    stillWanted = () => true,
    delays = TURN_RETRY_DELAYS,
    sleep = (ms: number) => new Promise<void>((done) => setTimeout(done, ms)),
  }: {
    stillWanted?: () => boolean;
    delays?: number[];
    sleep?: (ms: number) => Promise<void>;
  } = {},
): Promise<boolean> {
  for (let i = 0; ; i++) {
    try {
      await attempt();
      return true;
    } catch (e) {
      const busy = e instanceof ApiError && e.status === 409 && e.code === "turn_in_progress";
      if (!busy || i >= delays.length) throw e;
      await sleep(delays[i]);
      if (!stillWanted()) return false; // the chat was ended or replaced while waiting
    }
  }
}

/** One turn at a time: the composer waits until the previous message has been dealt with. */
export function composerBusy(state: {
  sending: number;
  assistantWorking: boolean;
  humanOwned: boolean;
}): boolean {
  return state.sending > 0 || (state.assistantWorking && !state.humanOwned);
}
