// Structural checks on the source: what the customer-facing bundle can reach, and that no
// component ever renders untrusted text as HTML.
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MessageList } from "../components/chat/message-list";
import { WidgetActions } from "../components/widget/widget-actions";

const ROOT = process.cwd();

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : /\.tsx?$/.test(name) ? [path] : [];
  });
}

function resolveImport(from: string, spec: string): string | null {
  const base = spec.startsWith("@/")
    ? join(ROOT, spec.slice(2))
    : spec.startsWith(".") ? resolve(dirname(from), spec) : null;
  if (!base) return null;
  return [`${base}.ts`, `${base}.tsx`, join(base, "index.tsx")].find(existsSync) ?? null;
}

function reachable(entries: string[]): string[] {
  const seen = new Set<string>();
  const queue = [...entries];
  while (queue.length) {
    const file = queue.pop()!;
    if (seen.has(file)) continue;
    seen.add(file);
    for (const [, spec] of readFileSync(file, "utf8").matchAll(/from\s+"([^"]+)"/g)) {
      const target = resolveImport(file, spec);
      if (target) queue.push(target);
    }
  }
  return [...seen].map((f) => relative(ROOT, f)).sort();
}

describe("customer and staff separation", () => {
  const entries = [
    ...files(join(ROOT, "app/widget")), ...files(join(ROOT, "app/store")),
    ...files(join(ROOT, "components/widget")), join(ROOT, "proxy.ts"),
  ];

  it("the widget and storefront reach only customer-safe modules", () => {
    const graph = reachable(entries);
    expect(graph.length).toBeGreaterThan(8);
    const staffOnly = /lib\/(session|workspace|live|support|actions)\b|components\/(inbox|notifications|staff|fault|verification|approval|action-)|\(dashboard\)/;
    expect(graph.filter((f) => staffOnly.test(f))).toEqual([]);
  });

  it("no customer-reachable source names a staff route, the sandbox outbox or a secret", () => {
    for (const file of reachable(entries)) {
      const source = readFileSync(join(ROOT, file), "utf8");
      // lib/api.ts declares the shared fetch helper and response types only.
      expect(source, file).not.toMatch(/sandbox\/outbox|sandbox\/faults|\/approve\b|\/inbox\b/);
      expect(source, file).not.toMatch(/GROQ|_SECRET|API_KEY|dev\/login/);
    }
  });
});

describe("untrusted text", () => {
  const attack = '<img src=x onerror="alert(1)"><script>alert(2)</script>';

  it("is never injected as HTML anywhere in the app", () => {
    const sources = ["app", "components", "lib"].flatMap((d) => files(join(ROOT, d)));
    for (const file of sources) {
      const source = readFileSync(file, "utf8").replace(/\/\*\*[\s\S]*?\*\//g, "");
      expect(source, file).not.toMatch(/dangerouslySetInnerHTML|\.innerHTML|eval\(/);
    }
    expect(readFileSync("public/embed.js", "utf8")).not.toMatch(/innerHTML|eval\(/);
  });

  it("stays inert in messages, citations and action cards", () => {
    const citation = {
      ref: 1, document_title: attack, version: 1, section_path: attack,
      quote: "[click](javascript:alert(3))",
    };
    const html = renderToStaticMarkup(
      <>
        <MessageList view="customer" messages={[
          { id: "1", role: "ai", content: attack, created_at: "2026-01-01", citations: [citation] },
          { id: "2", role: "system", content: attack, created_at: "2026-01-01" },
        ]} />
        <WidgetActions busy={false} decide={() => {}} actions={[{
          id: "a", type: "x", state: "awaiting_confirmation", summary: attack, params: {},
          params_hash: "h", result: null, expires_at: "",
        }]} />
      </>,
    );
    expect(html).not.toContain("<img");
    expect(html).not.toContain("<script");
    expect(html).not.toContain("href=");
    expect(html).toContain("&lt;img");
  });
});
