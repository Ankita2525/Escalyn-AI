// Staff-only types and helpers. The widget must never import this file.
// These decide what to show. The API enforces every rule itself.
import type { Action, Decision } from "./actions";
import type { Role } from "./api";
import type { ChatCitation, ThreadMessage } from "./chat";

export type InboxItem = {
  id: string; status: string; owner_type: "ai" | "human"; owner_user_id: string | null;
  owner_name: string | null; priority: string; last_message_at: string;
  customer_name: string | null; customer_email: string | null; verified: boolean;
  last_message: string | null; last_message_role: string | null; unread: number;
  pending_approvals: number; problem_actions: number;
};
export type Handoff = {
  id: string; reason: string; category: string; priority: string; created_at: string;
  accepted_at: string | null; accepted_by_name: string | null; run_id: string | null;
  summary: {
    customer_issue?: string; suggested_next_step?: string; reasons?: string[];
    open_questions?: string[]; action_history?: string[]; completed_actions?: string[];
    drafted_by?: string;
  };
};
export type ConversationDetail = {
  conversation: InboxItem; version: number; verified_until: string | null;
  messages: (ThreadMessage & { sensitive: boolean })[]; actions: Action[]; handoffs: Handoff[];
  notes: { id: string; content: string; author_name: string; created_at: string }[];
  runs: { id: string; status: string; outcome: string | null; created_at: string }[];
  suppressed: { content: string; suppressed_reason: string; created_at: string }[];
};
export type OrderLookup = {
  order_ref: string; problem: string | null;
  order: null | {
    status: string; total_cents: number; refunded_cents: number; currency: string;
    items: { sku: string; name: string; quantity: number }[];
  };
};
export type Copilot = {
  id: string; conversation_version: number; summary: string; intent: string;
  suggested_priority: string; open_questions: string[]; analysis_source: string;
  model_next_step: string; next_steps: string[]; action_history: string[];
  suggested_reply: string; reply_citations: ChatCitation[];
  internal_evidence: {
    document_title: string; version: number; section_path: string; snippet: string;
  }[];
  problems: string[]; provider: string; simulated: boolean;
};
export type Assignee = { user_id: string; name: string; role: Role };
export type Notification = {
  id: string; kind: "escalation" | "assigned" | "approval" | "action_problem";
  conversation_id: string; customer_name: string | null; created_at: string; read: boolean;
};
export type ApprovalItem = {
  action: Action; customer_name: string | null; customer_email: string | null;
  order_ref: string | null; amount_cents: number | null; currency: string | null;
  requirement: string; approver_name: string | null; rejected_by_name: string | null;
  decision_note: string | null; decided_at: string | null;
  checks: Pick<Decision, "stage" | "check_name" | "passed" | "detail">[];
  photo_evidence: string | null;
};
export type WidgetSettings = {
  display_name: string; brand_color: string; welcome_message: string;
  position: "left" | "right"; logo_text: string; allowed_origins: string[];
  widget_public_key: string;
  /** Phase 8C: push-to-talk voice and read-aloud in the widget (off by default). */
  voice_enabled?: boolean;
};

export const VIEWS = [
  ["open", "Open"], ["mine", "Mine"], ["unassigned", "Unassigned"], ["escalated", "Escalated"],
  ["approvals", "Pending approvals"], ["ai", "AI-owned"], ["human", "Human-owned"],
  ["resolved", "Resolved"], ["all", "All"],
] as const;
export const PRIORITIES = ["low", "normal", "high", "urgent"] as const;

export const customerLabel = (item: Pick<InboxItem, "customer_name" | "customer_email">) =>
  item.customer_name ?? item.customer_email ?? "Unverified visitor";

export const ownerLabel = (
  item: Pick<InboxItem, "owner_type" | "owner_name" | "status">,
) => {
  if (item.status === "resolved") return "Resolved";
  if (item.owner_type === "ai") return "AI-owned";
  return item.owner_name ? `With ${item.owner_name}` : "Waiting for a person";
};

export const NOTIFICATION_TEXT: Record<Notification["kind"], string> = {
  escalation: "New escalation",
  assigned: "A conversation was assigned to you",
  approval: "A refund is waiting for approval",
  action_problem: "An action failed or its outcome is unknown",
};

/** Why the reply box is disabled, or "" when this person may reply. */
export function replyBlocker(item: InboxItem, me: string): string {
  if (item.status === "resolved") return "Resolved. Reopen the conversation to reply.";
  if (item.owner_type === "ai") return "The AI owns this conversation. Take over to reply.";
  if (!item.owner_user_id) return "Nobody has claimed this yet. Take over to reply.";
  if (item.owner_user_id !== me) {
    return `${item.owner_name ?? "Someone else"} is handling this conversation.`;
  }
  return "";
}

export function allowed(item: InboxItem, me: string, role: Role) {
  const supervisor = role === "admin" || role === "manager";
  const open = item.status !== "resolved";
  const human = item.owner_type === "human";
  const mine = item.owner_user_id === me;
  return {
    takeover: open && (item.owner_user_id === null || item.owner_type === "ai"),
    release: open && human && (mine || supervisor),
    resolve: open && human && (mine || supervisor),
    reopen: !open,
    assignOthers: open && supervisor,
  };
}

/** Citation numbers mean nothing in a person's own message, so they are removed. */
export const draftToReply = (draft: string) =>
  draft.replace(/\s*\[\d+\]/g, "").trim();

export const dollars = (cents: number | null, currency: string | null = "USD") =>
  cents === null
    ? "—"
    : new Intl.NumberFormat("en-US", { style: "currency", currency: currency ?? "USD" })
        .format(cents / 100);

export const installSnippet = (host: string, key: string) =>
  `<script src="${host}/embed.js" data-widget-key="${key}" async></script>`;

export const parseOrigins = (text: string) =>
  text.split(/[\s,]+/).map((o) => o.trim()).filter(Boolean);
