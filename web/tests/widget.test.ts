import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { describe, expect, it } from "vitest";
import { speaker, stillPending } from "../lib/chat";
import { widgetCsp } from "../lib/csp";
import {
  customerActionStatus, loadSaved, persist, textOn, trustedParent, type Saved,
} from "../lib/widget";
import { isWidgetKey } from "../lib/widget-server";

function memory() {
  const data = new Map<string, string>();
  return {
    data,
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  };
}
const saved: Saved = { token: "t", conversationId: "c", expiresAt: "2030-01-01T00:00:00Z" };

describe("customer session persistence", () => {
  it("round-trips per widget key, so tenants never share a session", () => {
    const store = memory();
    persist("wk_a", saved, () => store);
    expect(loadSaved("wk_a", () => store)).toEqual(saved);
    expect(loadSaved("wk_b", () => store)).toBeNull();
    persist("wk_a", null, () => store);
    expect(store.data.size).toBe(0);
  });

  it("drops expired or broken records", () => {
    const store = memory();
    persist("wk_a", { ...saved, expiresAt: "2000-01-01T00:00:00Z" }, () => store);
    expect(loadSaved("wk_a", () => store)).toBeNull();
    expect(store.data.size).toBe(0);
    store.setItem("escalyn.widget.wk_a", "{oops");
    expect(loadSaved("wk_a", () => store)).toBeNull();
  });

  it("keeps working when third-party storage is blocked", () => {
    const blocked = () => {
      throw new Error("SecurityError");
    };
    expect(() => persist("wk_a", saved, blocked)).not.toThrow();
    expect(loadSaved("wk_a", blocked)).toBeNull();
  });
});

describe("embedding rules", () => {
  it("posts only to an allowlisted parent origin", () => {
    const allowed = ["https://shop.example.com"];
    expect(trustedParent("https://shop.example.com", allowed)).toBe(allowed[0]);
    for (const bad of [null, "*", "https://evil.example.com", "https://shop.example.com.evil.io"]) {
      expect(trustedParent(bad, allowed)).toBeNull();
    }
  });

  it("builds a CSP that fails closed and cannot be injected", () => {
    const base = { nonce: "abc", apiOrigin: "http://localhost:8000", dev: false };
    expect(widgetCsp({ ...base, allowedOrigins: [] })).toContain("frame-ancestors 'none'");
    const csp = widgetCsp({
      ...base,
      allowedOrigins: ["https://ok.example.com", "x; script-src *", "*", "https://a.com https://b"],
    });
    expect(csp).toContain("frame-ancestors https://ok.example.com;");
    expect(csp.match(/script-src/g)).toHaveLength(1);
    expect(csp).not.toContain("unsafe-eval");
    expect(csp).toContain("object-src 'none'");
    expect(isWidgetKey("wk_demo_acme")).toBe(true);
    expect(isWidgetKey("../../etc")).toBe(false);
  });

  it("accepts frame messages only from the widget's own window and origin", () => {
    const listeners: ((event: unknown) => void)[] = [];
    const frameWindow = {};
    const frame = {
      style: {} as Record<string, string>,
      contentWindow: frameWindow,
      attributes: {} as Record<string, string>,
      setAttribute(name: string, value: string) {
        this.attributes[name] = value;
      },
      src: "",
      id: "",
    };
    const context = {
      URL,
      encodeURIComponent,
      window: {
        location: { href: "http://127.0.0.1:3000/store", origin: "http://127.0.0.1:3000" },
        matchMedia: () => ({ matches: false, addEventListener: () => {} }),
        addEventListener: (_: string, fn: (event: unknown) => void) => listeners.push(fn),
      },
      document: {
        currentScript: {
          src: "http://localhost:3000/embed.js",
          getAttribute: () => "wk_demo_acme",
        },
        getElementById: () => null,
        createElement: () => frame,
        body: { appendChild: () => {} },
      },
    };
    runInNewContext(readFileSync("public/embed.js", "utf8"), context);
    expect(frame.src).toBe(
      "http://localhost:3000/widget/wk_demo_acme?parent=http%3A%2F%2F127.0.0.1%3A3000",
    );
    expect(frame.attributes.sandbox).not.toContain("allow-top-navigation");
    expect(frame.style.width).toBe("200px"); // the launcher is now a "Need help?" pill
    const data = { type: "escalyn:widget", open: true, position: "left" };
    listeners[0]({ origin: "http://evil.test", source: frameWindow, data });
    listeners[0]({ origin: "http://localhost:3000", source: {}, data });
    expect(frame.style.width).toBe("200px"); // the launcher is now a "Need help?" pill
    listeners[0]({ origin: "http://localhost:3000", source: frameWindow, data });
    expect([frame.style.width, frame.style.left]).toEqual(["400px", "12px"]);
  });
});

describe("what customers are told", () => {
  it("claims success only from a verified record", () => {
    const result = { verified: true, resource_ref: "RF-1" };
    expect(customerActionStatus({ state: "succeeded", result })).toContain("RF-1");
    for (const state of ["succeeded", "executing", "unknown_outcome", "awaiting_approval"]) {
      expect(customerActionStatus({ state, result: null })).not.toMatch(/completed and/i);
    }
  });

  it("always names AI and people differently", () => {
    expect(speaker("ai", "customer")).toBe("AI assistant");
    expect(speaker("operator", "customer", "Olivia")).toBe("Support agent (a person)");
    expect(speaker("operator", "staff", "Olivia")).toBe("Olivia (person)");
  });

  it("replaces an optimistic message once the server has it", () => {
    const pending = [{ clientId: "1" }, { clientId: "2" }];
    const stored = [{ id: "m", role: "customer", content: "", created_at: "", client_id: "1" }];
    expect(stillPending(pending, stored)).toEqual([{ clientId: "2" }]);
  });

  it("picks readable text on any brand colour", () => {
    expect(textOn("#0f766e")).toBe("#ffffff");
    expect(textOn("#fde047")).toBe("#000000");
  });
});

describe("safeBrand", () => {
  it("keeps a tenant's valid colour and never falls back to a legacy indigo", async () => {
    const { safeBrand, DEFAULT_BRAND } = await import("@/lib/widget");
    expect(DEFAULT_BRAND).toBe("#d3b477");
    expect(safeBrand("#0f766e")).toBe("#0f766e"); // legitimate tenant branding is preserved
    for (const bad of [undefined, null, "", "indigo", "#4338c", "#4338caa", "rgb(1,2,3)"]) expect(safeBrand(bad as string)).toBe("#d3b477");
  });
});
