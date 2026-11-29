import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type KnowledgeDocument } from "../lib/api";
import { citationLocation, isPending, statusLabel } from "../lib/knowledge";

afterEach(() => vi.unstubAllGlobals());

const doc = (over: Partial<KnowledgeDocument>): KnowledgeDocument => ({
  id: "1", title: "t", source_type: "md", visibility: "internal", tags: [], updated_at: "",
  searchable_version: null, latest: null, job: null, ...over,
});
const job = (status: string, attempts = 1) => ({
  status, attempts, max_attempts: 3, last_error: null,
});

describe("knowledge helpers", () => {
  it("keeps showing the live version while a new one is processed", () => {
    const d = doc({ searchable_version: 1, job: job("running") });
    expect(statusLabel(d)).toEqual({ text: "Processing (v1 searchable)", tone: "wait" });
    expect(isPending(d)).toBe(true);
  });

  it("shows retries and failures", () => {
    expect(statusLabel(doc({ job: job("queued", 1) })).text).toBe("Retrying, attempt 2 of 3");
    expect(statusLabel(doc({ job: job("failed", 3) }))).toEqual({ text: "Failed", tone: "bad" });
    expect(isPending(doc({ job: job("failed") }))).toBe(false);
  });

  it("formats citation locations without repeating the page", () => {
    const base = { ref: 1, chunk_id: "c", document_title: "d", version: 2, snippet: "" };
    expect(citationLocation({ ...base, section_path: "Page 3", page: 3, row: null }))
      .toBe("v2 · Page 3");
    expect(citationLocation({ ...base, section_path: "Q?", page: null, row: 4 }))
      .toBe("v2 · Q? · row 4");
  });

  it("lets the browser set the multipart content type", async () => {
    const fetchMock = vi.fn(async () => new Response("{}", { status: 201 }));
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    await api("/documents", { method: "POST", body, token: "t" });
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(init.body).toBe(body);
    expect(init.headers).toEqual({ Authorization: "Bearer t" });
  });
});
