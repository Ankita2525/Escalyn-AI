/** Scoped MCP credentials (Phase 8A). The secret exists only in the issue response. */

export type McpProfile = "staff-read" | "staff-ops";
export type McpCredential = {
  id: string; name: string; profile: McpProfile; scopes: string[]; display_prefix: string;
  user_id: string; user_name: string | null; expires_at: string; revoked_at: string | null;
  last_used_at: string | null; created_at: string; status: "active" | "expired" | "revoked";
};
export type IssuedCredential = { credential: McpCredential; secret: string };

export const EXPIRY_CHOICES: [number, string][] = [
  [8, "8 hours"], [24, "1 day"], [24 * 7, "7 days"], [24 * 30, "30 days"],
];

export const PROFILE_TEXT: Record<McpProfile, string> = {
  "staff-read":
    "Read only: knowledge search, inbox and conversations, orders, actions, traces, analytics.",
  "staff-ops":
    "Read, plus internal notes, reply drafts (never sent), assignment and priority.",
};

/** "in 3 h", "in 6 days", "2 h ago", "expired". Never claims a time it does not know. */
export function relative(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "never";
  const ms = new Date(iso).getTime() - now.getTime();
  const abs = Math.abs(ms);
  const unit = abs < 3_600_000 ? [Math.max(1, Math.round(abs / 60_000)), "min"]
    : abs < 86_400_000 ? [Math.round(abs / 3_600_000), "h"]
    : [Math.round(abs / 86_400_000), "days"];
  const text = `${unit[0]} ${unit[0] === 1 && unit[1] === "days" ? "day" : unit[1]}`;
  return ms >= 0 ? `in ${text}` : `${text} ago`;
}

/** Example client configuration: placeholders only, never a real credential. */
export function exampleConfig(): string {
  return JSON.stringify({
    mcpServers: {
      escalyn: {
        command: "uv",
        args: ["run", "--directory", "/ABSOLUTE/PATH/TO/escalyn-ai/backend", "python", "-m",
          "mcp_server"],
        env: {
          ESCALYN_API_URL: "http://localhost:8000",
          ESCALYN_MCP_CREDENTIAL_FILE: "/ABSOLUTE/PATH/TO/escalyn-mcp-credential",
        },
      },
    },
  }, null, 2);
}
