// Post-verification continuity for the customer widget. Nothing here is stored anywhere: the
// pending question is DERIVED from the conversation the customer already has (so it is scoped to
// that conversation and session, and disappears with them). Customer-safe: no staff imports.
import type { ThreadMessage } from "./chat";

/** The backend's own, code-generated reply when an account question arrives unverified. */
export const VERIFY_PROMPT = "Please verify your identity first";

export type Who = { verified: boolean; name: string | null; email: string | null };

/** The question to offer to continue: the customer message that immediately preceded the most recent
 * verification prompt, and only while that prompt is still the last thing said (no customer message
 * after it, so a continued or re-asked question is never offered twice). */
export function pendingQuestion(messages: Pick<ThreadMessage, "role" | "content">[]): string | null {
  let last = -1;
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i].role === "customer") return null; // the customer spoke after the prompt
    if (messages[i].role === "ai" && messages[i].content.startsWith(VERIFY_PROMPT)) { last = i; break; }
  }
  if (last < 0) return null;
  for (let i = last - 1; i >= 0; i--) if (messages[i].role === "customer") return messages[i].content;
  return null;
}

export const continueLabel = (question: string) =>
  /\b(order|track|ship|deliver|package|parcel)/i.test(question) ? "Continue checking my order" : "Continue with my question";

export const firstName = (name: string | null) => (name ?? "").trim().split(/\s+/)[0] || "there";

/** A pending question may be resumed only under the SAME verified identity that proved itself
 * while it was waiting, re-checked against the backend just before sending. */
export function canResume(proved: { email: string | null } | null, now: Who | null): boolean {
  return !!proved && !!now && now.verified && !!now.email && now.email === proved.email;
}
