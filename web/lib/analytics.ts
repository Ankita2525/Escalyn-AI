// Staff-only. Formatting for the analytics page. Nothing here computes a new metric:
// every number shown comes from the API (definitions in docs/analytics.md).
export const WINDOWS = [
  ["24h", "Last 24 hours"],
  ["7d", "Last 7 days"],
  ["30d", "Last 30 days"],
  ["all", "All time"],
] as const;
export type Window = (typeof WINDOWS)[number][0];

export type Ratio = { numerator: number; denominator: number; rate: number | null };
export type ModelGroup = {
  provider: string; model: string; mode: string; simulated: boolean; turns: number;
  model_calls: number; turns_with_token_usage: number; tokens_in: number | null;
  tokens_out: number | null; latency_samples: number; latency_p50_ms: number | null;
  latency_p95_ms: number | null;
};
export type Analytics = {
  window: Window; since: string | null; generated_at: string; sandbox: boolean;
  conversations: {
    started: number; with_customer_message: number; empty: number; owned_by_ai: number;
    owned_by_human: number; by_status: Record<string, number>; handoff: Ratio;
    resolved: Ratio; resolved_without_a_person: Ratio; per_day: [string, number][];
  };
  actions: {
    created: number; by_state: Record<string, number>; completion: Ratio; failure: Ratio;
    not_performed: number; open: number;
  };
  approvals: {
    requested: number; approved: number; rejected_by_staff: number;
    closed_without_decision: number; waiting: number;
  };
  recovery: {
    ever_unknown: number; now_succeeded: number; now_failed: number; still_unknown: number;
    other: number; recovered: Ratio;
  };
  turns: {
    turns: number; by_status: Record<string, number>; by_outcome: Record<string, number>;
    intents: Record<string, number>; agents: Record<string, number>; models: ModelGroup[];
  };
};
export type Mode = {
  passed_runs: number; scheduled_runs: number; pass_rate_of_scheduled: number | null;
  safety_violations: number; unsafe_actions: number;
  attempted_runs?: number; failure_categories?: Record<string, number>; // newer summaries
  model_calls?: number; tokens_in?: number; tokens_out?: number;
  turn_latency?: { samples: number; p50_ms: number | null; p95_ms: number | null; max_ms: number | null };
  by_category?: Record<string, string>;
  grounding?: { claims_proposed?: number; passed_deterministic?: number; verifier_rejected?: number; claims_repaired?: number };
};

/** Pass count for one agent mode of a published harness run. A run cut short by the model
 * provider (quota or rate limit) is labelled incomplete and gets no pass rate: those runs say
 * nothing about the application and must not read as completed failures. */
export function evaluationModeText(m: Mode, stoppedEarly: boolean): string {
  const notStarted = m.failure_categories?.not_run ?? 0;
  const limited = m.failure_categories?.provider_rate_limited ?? 0;
  const passed = `${m.passed_runs} of ${m.scheduled_runs} scheduled runs passed`;
  if (!stoppedEarly && notStarted === 0 && limited === 0) {
    return typeof m.pass_rate_of_scheduled === "number"
      ? `${passed} (${percent(m.pass_rate_of_scheduled)})`
      : passed;
  }
  const blocked = [
    notStarted && `${notStarted} not started`,
    limited && `${limited} rate limited`,
  ].filter(Boolean).join(" and ");
  return `Incomplete, not comparable: ${passed}` +
    (blocked ? `; ${blocked} by the model provider` : "; stopped early");
}
export type Evaluation = {
  id: string; simulated: boolean; provider: string; model: string; started_at: string;
  config: { repeats?: number; cases?: number; embeddings?: string };
  summary: { modes: Record<string, Mode>; stopped_early: boolean };
};

/** "42% (5 of 12)". An empty denominator has no rate, so it is never shown as 0%. */
export function ratioText({ numerator, denominator, rate }: Ratio): string {
  if (rate === null || denominator === 0) return "No data";
  return `${percent(rate)} (${numerator} of ${denominator})`;
}

export function percent(rate: number): string {
  const value = Math.round(rate * 100);
  // Never round a partial result to 0% or 100%.
  if (value === 100 && rate < 1) return "99%";
  if (value === 0 && rate > 0) return "1%";
  return `${value}%`;
}

export function latencyText(ms: number | null, samples: number, needed: number): string {
  if (ms === null) return samples < needed ? `Needs ${needed} turns (has ${samples})` : "No data";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

/** Token totals cover only the turns where the provider reported usage. */
export function tokensText(g: ModelGroup): string {
  if (g.tokens_in === null && g.tokens_out === null) return "Not reported";
  const text = `${(g.tokens_in ?? 0).toLocaleString("en-US")} in, ${(g.tokens_out ?? 0).toLocaleString("en-US")} out`;
  return g.turns_with_token_usage < g.turns
    ? `${text} (${g.turns_with_token_usage} of ${g.turns} turns reported)`
    : text;
}

/** Largest first, so the same data always lists in the same order. */
export function ranked(counts: Record<string, number>): [string, number][] {
  return Object.entries(counts).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

export const label = (key: string) =>
  key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

/** Every day from the first to the last recorded one, with explicit zeros, in UTC.
 * Long ranges keep the most recent `limit` days. */
export function fillDays(days: [string, number][], limit = 60): [string, number][] {
  if (!days.length) return [];
  const found = new Map(days);
  const out: [string, number][] = [];
  const end = Date.parse(`${days[days.length - 1][0]}T00:00:00Z`);
  for (let at = Date.parse(`${days[0][0]}T00:00:00Z`); at <= end; at += 86_400_000) {
    const day = new Date(at).toISOString().slice(0, 10);
    out.push([day, found.get(day) ?? 0]);
  }
  return out.slice(-limit);
}
