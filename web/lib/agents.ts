export type AgentInfo = { provider: string; model: string; simulated: boolean; mode: string };
export type AiStatus =
  | "replied" | "handed_off" | "human_owned" | "suppressed" | "interrupted" | "duplicate";
export type Citation = {
  ref: number; document_title: string; version: number; section_path: string | null;
  page: number | null; row: number | null; quote: string;
};
export type ChatMessage = {
  id: string; role: string; content: string; created_at: string; citations?: Citation[] | null;
};
export type PostedMessage = ChatMessage & {
  ai_status: AiStatus; reply: ChatMessage | null; simulated: boolean;
};
export type ConversationState = {
  id: string; status: string; owner_type: "ai" | "human"; owner_user_id: string | null;
  priority: string; version: number; last_message_at: string;
};
export type Run = {
  id: string; conversation_id: string; turn_id: string; mode: string; provider: string;
  model: string; simulated: boolean; status: string; outcome: string | null; attempts: number;
  hops: number; llm_calls: number; tool_calls: number; tokens_in: number | null;
  tokens_out: number | null; latency_ms: number | null; error_code: string | null;
  created_at: string;
};
export type TraceEvent = {
  id: number; kind: string; agent: string; name: string; status: string; started_at: string;
  duration_ms: number; tokens_in: number | null; tokens_out: number | null;
  attrs: Record<string, unknown>;
};
export type RunDetail = Run & {
  events: TraceEvent[];
  handoff: { summary: Record<string, unknown>; priority: string; created_at: string } | null;
  suggestion: { content: string; suppressed_reason: string; created_at: string } | null;
};

const AI_STATUS: Record<AiStatus, string> = {
  replied: "",
  handed_off: "Handed off to a person. The AI will not reply again unless released.",
  human_owned: "A person owns this conversation, so the AI did not reply.",
  suppressed: "The AI reply was held back because the conversation changed while it was working.",
  interrupted: "The turn was interrupted before replying. Resume it from the trace viewer.",
  duplicate: "This message was already received. It was not stored or answered twice.",
};

export const aiStatusText = (status: AiStatus) => AI_STATUS[status];

/** Unknown token counts are shown as unknown, never as zero. */
export const tokenLabel = (input: number | null, output: number | null) =>
  input === null && output === null ? "not reported" : `${input ?? "?"} in / ${output ?? "?"} out`;

export const modelLabel = (info: Pick<AgentInfo, "provider" | "model" | "simulated">) =>
  info.simulated
    ? `Mock model (deterministic simulation): ${info.model}`
    : `${info.provider}: ${info.model}`;

/** Offsets are relative to the first event, so overlapping (parallel) steps are visible. */
export function timeline(events: TraceEvent[]) {
  const start = (e: TraceEvent) => Date.parse(e.started_at);
  const zero = Math.min(...events.map(start));
  const end = Math.max(...events.map((e) => start(e) + e.duration_ms));
  const total = Math.max(end - zero, 1);
  return [...events]
    .sort((a, b) => start(a) - start(b) || a.id - b.id)
    .map((e) => ({
      event: e,
      offsetMs: start(e) - zero,
      left: ((start(e) - zero) / total) * 100,
      width: Math.max((e.duration_ms / total) * 100, 0.5),
    }));
}

export const canResume = (run: Pick<Run, "status">) =>
  run.status === "interrupted" || run.status === "running";
