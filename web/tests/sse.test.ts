import { describe, expect, it, vi } from "vitest";
import { coalesce, createParser, subscribe, type Frame, type LiveStatus } from "../lib/sse";

const frame = (event: string, data: object) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const change = (seq: number) =>
  frame("change", { seq, type: "message.created", conversation_id: "c", ref: null });

/** Each call to fetch answers with the next scripted response, then hangs. */
function server(script: (string[] | number)[]) {
  const urls: string[] = [];
  const headers: Record<string, string>[] = [];
  const fetchImpl = (async (url: string, init: RequestInit) => {
    urls.push(url);
    headers.push(init.headers as Record<string, string>);
    const next = script.shift();
    if (typeof next === "number") return new Response(null, { status: next });
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of next ?? []) controller.enqueue(new TextEncoder().encode(chunk));
        if (next) controller.close();
        else init.signal?.addEventListener("abort", () => controller.error(new Error("abort")));
      },
    });
    return new Response(body, { status: 200 });
  }) as unknown as typeof fetch;
  return { urls, headers, fetchImpl };
}

function run(script: (string[] | number)[]) {
  const fake = server(script);
  const seen: number[] = [];
  const statuses: LiveStatus[] = [];
  let syncs = 0;
  const stop = subscribe({
    url: "http://api/events",
    headers: { Authorization: "Bearer secret-token" },
    fetchImpl: fake.fetchImpl,
    backoffMs: 1,
    onSync: () => syncs++,
    onEvent: (e) => seen.push(e.seq),
    onStatus: (s) => statuses.push(s),
  });
  return { ...fake, seen, statuses, stop, syncs: () => syncs };
}

describe("SSE parser", () => {
  it("survives frames split at any byte and ignores heartbeats and bad JSON", () => {
    const wire = ": keep-alive\n\n" + frame("ready", { cursor: 3 }) +
      "event: change\ndata: {not json\n\n" + change(4).replaceAll("\n", "\r\n");
    for (const size of [1, 7, wire.length]) {
      const got: Frame[] = [];
      const feed = createParser((f) => got.push(f));
      for (let i = 0; i < wire.length; i += size) feed(wire.slice(i, i + size));
      expect(got.map((f) => f.event)).toEqual(["ready", "change"]);
    }
  });
});

describe("subscribe", () => {
  it("resumes from the last event, drops duplicates and resyncs on reconnect", async () => {
    const live = run([
      [frame("ready", { cursor: 5 }), change(6), change(7)],
      [frame("ready", { cursor: 7 }), change(7), change(6), change(8)],
    ]);
    await vi.waitFor(() => expect(live.urls.length).toBeGreaterThanOrEqual(3));
    live.stop();
    expect(live.seen).toEqual([6, 7, 8]);
    expect(live.urls.slice(0, 3)).toEqual([
      "http://api/events", "http://api/events?after=7", "http://api/events?after=8",
    ]);
    expect(live.syncs()).toBe(2);
    expect(live.statuses).toContain("reconnecting");
  });

  it("keeps the token in a header, never in the URL", async () => {
    const live = run([[frame("ready", { cursor: 0 })]]);
    await vi.waitFor(() => expect(live.urls.length).toBeGreaterThanOrEqual(2));
    live.stop();
    expect(live.urls.join(" ")).not.toContain("secret-token");
    expect(live.headers[0].Authorization).toBe("Bearer secret-token");
  });

  it("takes the server's cursor after a reset", async () => {
    const live = run([
      [frame("ready", { cursor: 90 })],
      [frame("reset", { cursor: 2 }), change(3)],
    ]);
    await vi.waitFor(() => expect(live.seen).toEqual([3]));
    live.stop();
  });

  it.each([401, 403, 404])("stops for good on HTTP %i", async (status) => {
    const live = run([status]);
    await vi.waitFor(() => expect(live.statuses).toContain("unauthorized"));
    await new Promise((r) => setTimeout(r, 20));
    expect(live.urls).toHaveLength(1);
  });

  it("stops when the server revokes access mid-stream, but rotates silently", async () => {
    const live = run([
      [frame("ready", { cursor: 1 }), frame("end", { reason: "rotate" })],
      [frame("ready", { cursor: 1 }), frame("end", { reason: "unauthorized" })],
    ]);
    await vi.waitFor(() => expect(live.statuses).toContain("unauthorized"));
    expect(live.statuses).not.toContain("reconnecting");
    expect(live.urls).toHaveLength(2);
  });

  it("retries server errors and can be stopped", async () => {
    const live = run([500, 500, [frame("ready", { cursor: 0 })]]);
    await vi.waitFor(() => expect(live.statuses).toContain("live"));
    live.stop();
    const calls = live.urls.length;
    await new Promise((r) => setTimeout(r, 20));
    expect(live.urls.length).toBe(calls);
  });
});

describe("coalesce", () => {
  it("never overlaps and runs once more after requests made while busy", async () => {
    let active = 0;
    let most = 0;
    let runs = 0;
    const go = coalesce(async () => {
      most = Math.max(most, ++active);
      await new Promise((r) => setTimeout(r, 5));
      active--;
      runs++;
    });
    go();
    go();
    go();
    await vi.waitFor(() => expect(runs).toBe(2));
    await new Promise((r) => setTimeout(r, 20));
    expect([runs, most]).toEqual([2, 1]);
  });
});
