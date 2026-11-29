import { describe, expect, it } from "vitest";
import { EXPIRY_CHOICES, exampleConfig, relative } from "@/lib/mcp";

describe("MCP access helpers", () => {
  const now = new Date("2026-11-28T12:00:00Z");
  it("describes times relative to now", () => {
    expect(relative("2026-11-28T20:00:00Z", now)).toBe("in 8 h");
    expect(relative("2026-12-05T12:00:00Z", now)).toBe("in 7 days");
    expect(relative("2026-11-29T12:00:00Z", now)).toBe("in 1 day");
    expect(relative("2026-11-28T11:30:00Z", now)).toBe("30 min ago");
    expect(relative(null, now)).toBe("never");
  });
  it("offers only expiries the backend accepts (1-720 hours)", () => {
    for (const [hours] of EXPIRY_CHOICES) expect(hours >= 1 && hours <= 720).toBe(true);
  });
  it("example configuration uses a credential file placeholder and never a secret", () => {
    const text = exampleConfig();
    expect(text).toContain("ESCALYN_MCP_CREDENTIAL_FILE");
    expect(text).not.toMatch(/esk_mcp_[A-Za-z0-9_-]{8,}/);
    expect(text).not.toContain("ESCALYN_MCP_CREDENTIAL\"");
    expect(JSON.parse(text).mcpServers.escalyn.args).toContain("mcp_server");
  });
});
