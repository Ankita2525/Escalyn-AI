/** Types and wording for the read-only Integrations and Agent settings pages. Every label is
 * derived from what the API measured or read; a failure is never shown as success. */

export type Health = {
  status: "ok" | "unhealthy" | "unreachable" | "not_configured";
  detail: string | null;
  latency_ms: number | null;
  sandbox: boolean | null;
};
export type CallRow = { provider: string | null; simulated: boolean | null; status: string; calls: number };
export type ModelStatus = {
  provider: string; simulated: boolean; default_model: string; role_models: Record<string, string>;
  credential_configured: boolean; live_check: boolean; calls_24h: CallRow[];
  last_call_at: string | null;
};
export type Embeddings = {
  provider: string; model: string; semantic: boolean; indexed_documents: number; chunks: number;
  index_models: Record<string, number>; index_matches_config: boolean | null;
};
export type Integrations = {
  generated_at: string;
  commerce: {
    kind: string; configured: boolean; health: Health; checked_at: string;
    request_timeout_seconds: number; connect_timeout_seconds: number;
    failure_injection_available: boolean;
    actions_24h: Record<string, number>; lookups_24h: Record<string, number>;
  };
  model: ModelStatus;
  embeddings: Embeddings;
};
export type Setting = { key: string; label: string; value: string | number | boolean; unit: string | null };
export type SettingsGroup = { id: string; title: string; description: string; items: Setting[] };
export type AgentSettings = { source: string; editable: boolean; groups: SettingsGroup[] };

export type Tone = "good" | "bad" | "neutral";
export type View = { tone: Tone; label: string; detail: string };

export function healthView(h: Health): View {
  const took = h.latency_ms === null ? "" : ` after ${h.latency_ms} ms`;
  switch (h.status) {
    case "ok":
      return {
        tone: "good", label: "Reachable",
        detail: `Health check answered in ${h.latency_ms ?? "?"} ms.` +
          (h.sandbox ? " SANDBOX service." : ""),
      };
    case "unreachable":
      return {
        tone: "bad", label: "Unreachable",
        detail: h.detail === "timeout"
          ? `No answer within the timeout${took}.`
          : `No connection could be made${took} (refused, or host not found).`,
      };
    case "unhealthy":
      return {
        tone: "bad", label: "Responding with errors",
        detail: `The health check answered ${(h.detail ?? "").replace("http_", "HTTP ")}${took}.`,
      };
    default:
      return {
        tone: "neutral", label: "Not configured",
        detail: "COMMERCE_BASE_URL is empty: order lookups and actions are unavailable.",
      };
  }
}

export function modelView(m: ModelStatus): View {
  if (m.simulated)
    return {
      tone: "neutral", label: "Simulated (mock model)",
      detail: "Rule-based stand-in for development and tests. It is not a language model.",
    };
  if (!m.credential_configured)
    return { tone: "bad", label: "Credential missing", detail: "No API key is configured." };
  return {
    tone: "neutral", label: "Real model configured (not tested live)",
    detail: "An API key is present. It is not tested from this page, because a test call " +
      "would spend provider quota. Recorded calls below show how the model actually behaved.",
  };
}

export function callTotals(rows: CallRow[]): { total: number; ok: number; failed: number } {
  const total = rows.reduce((n, r) => n + r.calls, 0);
  const ok = rows.filter((r) => r.status === "ok").reduce((n, r) => n + r.calls, 0);
  return { total, ok, failed: total - ok };
}

export function indexView(e: Embeddings): View {
  if (e.index_matches_config === null)
    return { tone: "neutral", label: "Nothing indexed yet", detail: "Upload a document to build the index." };
  if (!e.index_matches_config) {
    const built = Object.keys(e.index_models).join(", ");
    return {
      tone: "bad", label: "Index does not match the configuration",
      detail: `Chunks were embedded with ${built}; the configuration says ${e.model}. ` +
        "Re-index the documents before relying on search.",
    };
  }
  return {
    tone: e.semantic ? "good" : "neutral",
    label: e.semantic ? "Index matches the configured model"
      : "Index matches (hash embeddings: not semantic)",
    detail: `${e.indexed_documents} document(s), ${e.chunks} chunk(s) embedded with ${e.model}.`,
  };
}

function duration(seconds: number): string {
  if (!Number.isInteger(seconds) || seconds < 60) return `${seconds} s`;
  if (seconds % 3600 === 0) return `${seconds / 3600} h`;
  if (seconds % 60 === 0) return `${seconds / 60} min`;
  return `${seconds} s`;
}

export function formatSetting(s: Setting): string {
  if (typeof s.value === "boolean") return s.value ? "Yes" : "No";
  if (typeof s.value === "string") return s.value;
  if (s.unit === "cents")
    return (s.value / 100).toLocaleString("en-US", { style: "currency", currency: "USD" });
  if (s.unit === "s") return duration(s.value);
  const number = s.value.toLocaleString("en-US");
  return s.unit ? `${number} ${s.unit}` : number;
}
