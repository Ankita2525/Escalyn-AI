// Shared by the widget and the dashboard. Customer-safe: import nothing staff-only here.
export type ChatCitation = {
  ref: number;
  document_title: string;
  version: number;
  section_path: string | null;
  quote: string;
};
export type ThreadMessage = {
  id: string;
  role: string;
  content: string;
  created_at: string;
  citations?: ChatCitation[] | null;
  client_id?: string | null;
  author_name?: string | null;
  /** AI replies only: whether the model turn that wrote it ran on the mock (recorded run). */
  simulated_turn?: boolean | null;
  /** Phase 8C: the API allows this message to be read aloud (it still checks on request). */
  speakable?: boolean;
};

/** Who is speaking. AI and people are always told apart in words, not only by colour. */
export function speaker(role: string, view: "customer" | "staff", name?: string | null): string {
  if (role === "ai") return "AI assistant";
  if (role === "system") return "Notice";
  if (role === "operator") {
    if (view === "customer") return "Support agent (a person)";
    return `${name ?? "Staff"} (person)`;
  }
  return view === "customer" ? "You" : "Customer";
}

/** Optimistic messages disappear once the server's copy (same client_id) arrives. */
export function stillPending<T extends { clientId: string }>(
  pending: T[],
  messages: ThreadMessage[],
): T[] {
  const stored = new Set(messages.map((m) => m.client_id).filter(Boolean));
  return pending.filter((p) => !stored.has(p.clientId));
}
