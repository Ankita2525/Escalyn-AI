/** Website ingestion (Phase 8B): types and display helpers for /knowledge/websites. */
import type { Role } from "./api";

export type CrawlStatus = "queued" | "running" | "completed" | "failed" | "cancelled";
export type ReviewState = "unreviewed" | "published" | "update_pending" | "rejected";

export interface CrawlJob {
  id: string;
  mode: "page" | "site";
  start_url: string;
  allowed_host: string;
  max_pages: number;
  max_depth: number;
  status: CrawlStatus;
  cancel_requested: boolean;
  pages_discovered: number;
  pages_fetched: number;
  pages_new: number;
  pages_updated: number;
  pages_unchanged: number;
  pages_skipped: number;
  pages_failed: number;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface CrawlJobPage {
  id: string;
  url: string;
  depth: number;
  status: "queued" | "done" | "skipped" | "failed";
  outcome: string | null;
  reason: string | null;
  web_page_id: string | null;
}

export interface CrawlDetail extends CrawlJob {
  pages: CrawlJobPage[];
}

export interface WebPage {
  id: string;
  url: string;
  title: string;
  review_state: ReviewState;
  document_id: string | null;
  visibility: "internal" | "public" | null;
  indexing: string | null;
  retrieved_at: string | null;
  http_status: number | null;
  injection_signals: string[];
  hidden_text_removed: number;
  duplicate_of: string | null;
  reviewed_at: string | null;
}

export interface WebPageDetail extends WebPage {
  preview: string;
  preview_truncated: boolean;
  pending_preview: string | null;
  pending_hash: string | null;
  etag: string | null;
  last_modified: string | null;
  content_hash: string | null;
}

/** The hash of exactly the text on the review screen. The API publishes only if the page still
 * has this text, so a re-crawl between reading and clicking can never publish unseen text. */
export const reviewedHash = (p: WebPageDetail): string | null =>
  p.review_state === "update_pending" && p.pending_hash ? p.pending_hash : p.content_hash;

export const isActive = (j: CrawlJob) => j.status === "queued" || j.status === "running";

/** Pages finished so far, out of the pages the crawl knows about (never above 100%). */
export function progress(j: CrawlJob): { done: number; total: number; percent: number } {
  const done = j.pages_new + j.pages_updated + j.pages_unchanged + j.pages_skipped + j.pages_failed;
  const total = Math.max(j.pages_discovered, done, j.mode === "page" ? 1 : 0);
  return { done, total, percent: total ? Math.min(100, Math.round((done / total) * 100)) : 0 };
}

export function jobLabel(j: CrawlJob): { text: string; tone: "ok" | "wait" | "bad" } {
  if (j.status === "running" && j.cancel_requested) return { text: "Cancelling…", tone: "wait" };
  return {
    queued: { text: "Queued", tone: "wait" as const },
    running: { text: "Crawling", tone: "wait" as const },
    completed: { text: "Completed", tone: "ok" as const },
    failed: { text: "Failed", tone: "bad" as const },
    cancelled: { text: "Cancelled", tone: "bad" as const },
  }[j.status];
}

const OUTCOMES: Record<string, string> = {
  new: "New page",
  updated: "Updated",
  update_pending: "Changed: awaiting review",
  unchanged: "Unchanged",
  duplicate: "Duplicate content",
  robots: "Blocked by robots.txt",
  noindex: "Page asks not to be indexed",
  empty: "No readable text",
  bad_type: "Not a web page",
  refused: "Refused for safety",
  too_large: "Too large",
  http_error: "Site returned an error",
  error: "Could not fetch",
  extraction: "Could not read the page",
  limit: "Document limit reached",
  cancelled: "Cancelled",
};

export function outcomeLabel(p: CrawlJobPage): string {
  if (p.status === "queued") return "Waiting";
  return OUTCOMES[p.outcome ?? ""] ?? p.outcome ?? p.status;
}

export const REVIEW_LABELS: Record<ReviewState, string> = {
  unreviewed: "Internal: not reviewed",
  published: "Published to customers",
  update_pending: "Published: change awaiting review",
  rejected: "Rejected",
};

export const SIGNAL_LABELS: Record<string, string> = {
  instructions_in_visible_text: "Visible text contains instructions aimed at an AI assistant",
  instructions_in_hidden_text: "Hidden text contained instructions aimed at an AI assistant (removed)",
};

/** Only admins publish. The backend enforces this independently; this only hides buttons. */
export function reviewActions(role: Role, p: WebPage): ("publish" | "unpublish" | "reject")[] {
  const out: ("publish" | "unpublish" | "reject")[] = [];
  const indexed = p.indexing === "ready" || p.review_state === "update_pending";
  if (role === "admin" && p.document_id && indexed &&
      (p.review_state === "unreviewed" || p.review_state === "update_pending" ||
       p.review_state === "rejected")) out.push("publish");
  if (role === "admin" && p.review_state !== "unreviewed" && p.review_state !== "rejected" &&
      p.visibility === "public") out.push("unpublish");
  if ((role === "admin" || role === "manager") && p.review_state === "unreviewed") out.push("reject");
  return out;
}
