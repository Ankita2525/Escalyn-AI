// Phase 8.0: simulated (mock model) answers must never look like a real model's.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MessageList } from "../components/chat/message-list";
import { SimulationNotice } from "../components/widget/simulation-notice";
import type { ThreadMessage } from "../lib/chat";

const ai = (simulated_turn: boolean | null | undefined): ThreadMessage => ({
  id: `m-${String(simulated_turn)}`, role: "ai", content: "Returns are accepted within 30 days.",
  created_at: "2026-11-28T00:00:00Z", citations: [], simulated_turn,
});

describe("simulated-answer labels", () => {
  it("shows a persistent notice in the widget only when the provider is simulated", () => {
    const on = renderToStaticMarkup(<SimulationNotice simulated />);
    expect(on).toContain('role="note"');
    expect(on).toContain("Simulated answers");
    expect(on).toContain("not a real AI model");
    expect(renderToStaticMarkup(<SimulationNotice simulated={false} />)).toBe("");
  });

  it("tags each simulated reply without changing the speaker label", () => {
    const html = renderToStaticMarkup(
      <MessageList messages={[ai(true), ai(false), ai(null)]} view="customer" />,
    );
    // The author line stays exactly "AI assistant" (the E2E journey matches it exactly).
    expect(html.match(/<p class="[^"]*">AI assistant<\/p>/g)).toHaveLength(3);
    expect(html.match(/Simulated answer \(mock model\)/g)).toHaveLength(1);
  });

  it("never tags people's messages", () => {
    const person = { ...ai(true), id: "op", role: "operator" };
    expect(renderToStaticMarkup(<MessageList messages={[person]} view="customer" />))
      .not.toContain("Simulated answer");
  });
});
