import { describe, expect, it } from "vitest";
import {
  type CrawlJob,
  type WebPage,
  isActive,
  jobLabel,
  outcomeLabel,
  progress,
  reviewActions,
} from "@/lib/crawl";

const job = (over: Partial<CrawlJob>): CrawlJob => ({
  id: "j", mode: "site", start_url: "https://help.example.com/", allowed_host: "help.example.com",
  max_pages: 10, max_depth: 1, status: "running", cancel_requested: false, pages_discovered: 4,
  pages_fetched: 0, pages_new: 1, pages_updated: 0, pages_unchanged: 0, pages_skipped: 1,
  pages_failed: 0, error: null, created_at: "", started_at: null, finished_at: null, ...over,
});
const page = (over: Partial<WebPage>): WebPage => ({
  id: "p", url: "https://help.example.com/a", title: "A", review_state: "unreviewed",
  document_id: "d", visibility: "internal", indexing: "ready", retrieved_at: null,
  http_status: 200, injection_signals: [], hidden_text_removed: 0, duplicate_of: null,
  reviewed_at: null, ...over,
});

describe("crawl progress", () => {
  it("counts finished pages against discovered pages, capped at 100%", () => {
    expect(progress(job({}))).toEqual({ done: 2, total: 4, percent: 50 });
    expect(progress(job({ pages_discovered: 1, pages_new: 3 })).percent).toBe(100);
    expect(progress(job({ mode: "page", pages_discovered: 0, pages_new: 0, pages_skipped: 0 })))
      .toEqual({ done: 0, total: 1, percent: 0 });
  });
  it("labels states, including a pending cancellation", () => {
    expect(jobLabel(job({ cancel_requested: true })).text).toBe("Cancelling…");
    expect(jobLabel(job({ status: "failed" })).tone).toBe("bad");
    expect(isActive(job({ status: "queued" }))).toBe(true);
    expect(isActive(job({ status: "cancelled" }))).toBe(false);
  });
  it("explains why a page was skipped", () => {
    const p = { id: "x", url: "u", depth: 1, reason: null, web_page_id: null };
    expect(outcomeLabel({ ...p, status: "skipped", outcome: "robots" })).toBe("Blocked by robots.txt");
    expect(outcomeLabel({ ...p, status: "skipped", outcome: "refused" })).toBe("Refused for safety");
    expect(outcomeLabel({ ...p, status: "queued", outcome: null })).toBe("Waiting");
  });
});

describe("review permissions (display only; the API enforces them)", () => {
  it("lets only admins publish, and only indexed pages", () => {
    expect(reviewActions("admin", page({}))).toEqual(["publish", "reject"]);
    expect(reviewActions("manager", page({}))).toEqual(["reject"]);
    expect(reviewActions("operator", page({}))).toEqual([]);
    expect(reviewActions("admin", page({ indexing: "processing" }))).toEqual(["reject"]);
    expect(reviewActions("admin", page({ document_id: null }))).toEqual(["reject"]);
  });
  it("offers updates and unpublishing for published pages", () => {
    const live = page({ review_state: "published", visibility: "public" });
    expect(reviewActions("admin", live)).toEqual(["unpublish"]);
    expect(reviewActions("admin", { ...live, review_state: "update_pending" }))
      .toEqual(["publish", "unpublish"]);
    expect(reviewActions("manager", { ...live, review_state: "update_pending" })).toEqual([]);
  });
});

describe("publication is bound to the reviewed text", () => {
  it("sends the hash of the text on screen: the update when one is pending", async () => {
    const { reviewedHash } = await import("@/lib/crawl");
    const base = {
      ...page({}), preview: "old", preview_truncated: false, pending_preview: null,
      pending_hash: null, etag: null, last_modified: null, content_hash: "a".repeat(64),
    };
    expect(reviewedHash(base)).toBe("a".repeat(64));
    expect(reviewedHash({ ...base, review_state: "update_pending", pending_preview: "new",
      pending_hash: "b".repeat(64) })).toBe("b".repeat(64));
  });
});
