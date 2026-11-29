import { describe, expect, it } from "vitest";
import { NAV, pageLabel } from "@/lib/nav";

describe("dashboard navigation", () => {
  it("names the page for exact and nested paths, preferring the most specific entry", () => {
    expect(pageLabel("/inbox")).toBe("Inbox");
    expect(pageLabel("/inbox/0b7c")).toBe("Inbox");
    expect(pageLabel("/knowledge/search")).toBe("Retrieval playground");
    expect(pageLabel("/knowledge")).toBe("Knowledge base");
    expect(pageLabel("/integrations")).toBe("Integrations");
    expect(pageLabel("/inboxes")).toBeUndefined();
  });
  it("shows the read-only configuration pages to admins and managers only", () => {
    for (const href of ["/integrations", "/agent-settings", "/analytics"]) {
      expect(NAV.find((i) => i.href === href)?.roles).toEqual(["admin", "manager"]);
    }
  });
});

describe("page titles", () => {
  it("every dashboard section sets the title its menu entry shows", async () => {
    const { readFileSync } = await import("node:fs");
    for (const { href, label } of NAV) {
      const layout = readFileSync(`app/(dashboard)${href}/layout.tsx`, "utf8");
      expect(layout, href).toContain(`title: "${label}"`);
    }
  });
});

describe("website sources", () => {
  it("is listed for admins and managers only, under the knowledge base", () => {
    expect(NAV.find((i) => i.href === "/knowledge/websites")?.roles).toEqual(["admin", "manager"]);
    expect(pageLabel("/knowledge/websites")).toBe("Website sources");
  });
});
