// Live updates over fetch(), not EventSource: the token goes in the Authorization header,
// never in a URL. Events carry identifiers only, so callers respond by refetching through
// the normal authorized API. That makes replays and duplicates harmless.

export type LiveEvent = { seq: number; type: string; conversation_id: string; ref: string | null };
export type LiveStatus = "connecting" | "live" | "reconnecting" | "unauthorized";
export type Frame = { event: string; data: Record<string, unknown> };

/** Incremental Server-Sent Events parser: chunks may split lines and frames anywhere. */
export function createParser(onFrame: (frame: Frame) => void) {
  let buffer = "";
  let event = "";
  let data: string[] = [];
  return (chunk: string) => {
    buffer += chunk;
    for (;;) {
      const end = buffer.indexOf("\n");
      if (end < 0) return;
      const line = buffer.slice(0, end).replace(/\r$/, "");
      buffer = buffer.slice(end + 1);
      if (line === "") {
        if (event && data.length) {
          try {
            onFrame({ event, data: JSON.parse(data.join("\n")) });
          } catch {
            // A malformed frame is dropped; the next sync refetches the truth.
          }
        }
        event = "";
        data = [];
      } else if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      // "id:" repeats data.seq; ":" lines are heartbeats.
    }
  };
}

export type SubscribeOptions = {
  url: string;
  headers: Record<string, string>;
  /** Called after every (re)connection: fetch a fresh snapshot. */
  onSync: () => void;
  onEvent: (event: LiveEvent) => void;
  onStatus: (status: LiveStatus) => void;
  fetchImpl?: typeof fetch;
  /** The server sends a heartbeat every 10 s; silence this long means a dead link. */
  idleMs?: number;
  backoffMs?: number;
};

export function subscribe(options: SubscribeOptions): () => void {
  const { idleMs = 30_000, backoffMs = 1000 } = options;
  const request = options.fetchImpl ?? ((input, init) => fetch(input, init));
  let cursor: number | null = null;
  let stopped = false;
  let controller: AbortController | null = null;
  let wake: (() => void) | null = null;

  const pause = (ms: number) =>
    new Promise<void>((resolve) => {
      const timer = setTimeout(resolve, ms);
      wake = () => {
        clearTimeout(timer);
        resolve();
      };
    });

  async function run() {
    let failures = 0;
    options.onStatus("connecting");
    while (!stopped) {
      controller = new AbortController();
      let idle: ReturnType<typeof setTimeout> | undefined;
      const watch = () => {
        clearTimeout(idle);
        idle = setTimeout(() => controller?.abort(), idleMs);
      };
      let ending = "";
      let minimumWait = 0;
      try {
        watch();
        const url = cursor === null ? options.url : `${options.url}?after=${cursor}`;
        const res = await request(url, {
          headers: { ...options.headers, Accept: "text/event-stream" },
          cache: "no-store",
          signal: controller.signal,
        });
        if ([401, 403, 404].includes(res.status)) ending = "unauthorized";
        else if (!res.ok || !res.body) minimumWait = res.status === 429 ? 10_000 : 0;
        else {
          const parse = createParser(({ event, data }) => {
            if (event === "ready" || event === "reset") {
              // "reset": our cursor is unknown to this database. Take the server's.
              cursor = Number(data.cursor);
              failures = 0;
              options.onStatus("live");
              options.onSync();
            } else if (event === "change") {
              const change = data as unknown as LiveEvent;
              if (cursor !== null && change.seq <= cursor) return; // duplicate
              cursor = change.seq;
              options.onEvent(change);
            } else if (event === "end") ending = String(data.reason);
          });
          const reader = res.body.getReader();
          const decoder = new TextDecoder();
          for (;;) {
            const { value, done } = await reader.read();
            if (done || stopped) break;
            watch();
            parse(decoder.decode(value, { stream: true }));
            if (ending) break;
          }
          void reader.cancel().catch(() => {});
        }
      } catch {
        // Network error or idle abort: reconnect with the cursor.
      }
      clearTimeout(idle);
      if (stopped) return;
      if (ending === "unauthorized") return options.onStatus("unauthorized");
      if (ending === "rotate") continue;
      options.onStatus("reconnecting");
      failures += 1;
      await pause(Math.max(minimumWait, Math.min(backoffMs * 2 ** (failures - 1), 15_000)));
    }
  }

  void run();
  return () => {
    stopped = true;
    controller?.abort();
    wake?.();
  };
}

/** One refresh at a time, plus at most one more if asked meanwhile. Stops a slow, older
 * response from overwriting a newer one. */
export function coalesce(work: () => Promise<void>): () => void {
  let running = false;
  let again = false;
  const run = async () => {
    if (running) {
      again = true;
      return;
    }
    running = true;
    do {
      again = false;
      await work().catch(() => {});
    } while (again);
    running = false;
  };
  return () => void run();
}
