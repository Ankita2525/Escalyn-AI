import { describe, expect, it } from "vitest";
import {
  callTotals, formatSetting, healthView, indexView, modelView, type Embeddings, type Health,
  type ModelStatus, type Setting,
} from "@/lib/system";

const health = (h: Partial<Health>): Health => ({
  status: "ok", detail: null, latency_ms: null, sandbox: null, ...h,
});

describe("commerce health wording", () => {
  it("shows reachability with the measured latency, and says when it is a sandbox", () => {
    expect(healthView(health({ status: "ok", latency_ms: 12, sandbox: true }))).toEqual({
      tone: "good", label: "Reachable", detail: "Health check answered in 12 ms. SANDBOX service.",
    });
  });
  it("never turns a failure into success", () => {
    expect(healthView(health({ status: "unreachable", detail: "timeout", latency_ms: 2001 })))
      .toMatchObject({ tone: "bad", label: "Unreachable" });
    expect(healthView(health({ status: "unreachable", detail: "connection_failed" })).detail)
      .toMatch(/connection/i);
    expect(healthView(health({ status: "unhealthy", detail: "http_503", latency_ms: 4 })))
      .toMatchObject({ tone: "bad", label: "Responding with errors" });
    expect(healthView(health({ status: "unhealthy", detail: "http_503" })).detail)
      .toContain("HTTP 503");
    expect(healthView(health({ status: "not_configured" })))
      .toMatchObject({ tone: "neutral", label: "Not configured" });
  });
});

describe("model status wording", () => {
  const base: ModelStatus = {
    provider: "groq", simulated: false, default_model: "m", role_models: {},
    credential_configured: true, live_check: false, calls_24h: [], last_call_at: null,
  };
  it("labels the mock as a simulation and never claims a live check", () => {
    expect(modelView({ ...base, provider: "mock", simulated: true, credential_configured: false }))
      .toMatchObject({ tone: "neutral", label: "Simulated (mock model)" });
    const real = modelView(base);
    // Never green: nothing here proved the key works; recorded calls are shown separately.
    expect(real).toMatchObject({ tone: "neutral", label: "Real model configured (not tested live)" });
    expect(real.detail).toMatch(/quota/i);
  });
  it("flags a real provider without a credential", () => {
    expect(modelView({ ...base, credential_configured: false }))
      .toMatchObject({ tone: "bad", label: "Credential missing" });
  });
  it("totals recorded calls by outcome", () => {
    expect(callTotals([
      { provider: "groq", simulated: false, status: "ok", calls: 7 },
      { provider: "groq", simulated: false, status: "rate_limited", calls: 2 },
      { provider: "mock", simulated: true, status: "ok", calls: 3 },
    ])).toEqual({ total: 12, ok: 10, failed: 2 });
  });
});

describe("knowledge index wording", () => {
  const emb: Embeddings = {
    provider: "fastembed", model: "BAAI/bge-small-en-v1.5", semantic: true,
    indexed_documents: 3, chunks: 21, index_models: { "BAAI/bge-small-en-v1.5": 21 },
    index_matches_config: true,
  };
  it("distinguishes match, mismatch and empty", () => {
    expect(indexView(emb).tone).toBe("good");
    const other = indexView({ ...emb, index_models: { "old/model": 21 }, index_matches_config: false });
    expect(other.tone).toBe("bad");
    expect(other.detail).toContain("old/model");
    expect(indexView({ ...emb, indexed_documents: 0, chunks: 0, index_models: {},
      index_matches_config: null })).toMatchObject({ tone: "neutral", label: "Nothing indexed yet" });
  });
  it("labels hash embeddings as not semantic", () => {
    expect(indexView({ ...emb, provider: "hash", semantic: false }).label).toMatch(/not semantic/i);
  });
});

describe("settings values", () => {
  const item = (value: Setting["value"], unit: string | null = null): Setting => ({
    key: "K", label: "L", value, unit,
  });
  it("formats units without losing the raw value", () => {
    expect(formatSetting(item(10_000, "cents"))).toBe("$100.00");
    expect(formatSetting(item(1800, "s"))).toBe("30 min");
    expect(formatSetting(item(7200, "s"))).toBe("2 h");
    expect(formatSetting(item(45, "s"))).toBe("45 s");
    expect(formatSetting(item(2.5, "s"))).toBe("2.5 s");
    expect(formatSetting(item(12_000, "tokens"))).toBe("12,000 tokens");
    expect(formatSetting(item(5, "per hour"))).toBe("5 per hour");
    expect(formatSetting(item(7, "days"))).toBe("7 days");
    expect(formatSetting(item("multi"))).toBe("multi");
    expect(formatSetting(item(true))).toBe("Yes");
    expect(formatSetting(item(0.65))).toBe("0.65");
  });
});
