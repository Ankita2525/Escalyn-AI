import type { Role } from "@/lib/api";

export type NavGroup = "Workspace" | "Customer operations" | "AI intelligence" | "Knowledge"
  | "Developer tools" | "Administration";
export const NAV_GROUPS: NavGroup[] = ["Workspace", "Customer operations", "AI intelligence",
  "Knowledge", "Developer tools", "Administration"];

// Every route is unchanged; only the grouping is new. Role visibility is unchanged.
export const NAV: { href: string; icon: string; label: string; group: NavGroup; roles?: Role[] }[] = [
  { href: "/overview", icon: "home", label: "Overview", group: "Workspace" },
  { href: "/inbox", icon: "inbox", label: "Inbox", group: "Customer operations" },
  { href: "/approvals", icon: "shield", label: "Approvals", group: "Customer operations" },
  { href: "/sandbox-inbox", icon: "mail", label: "Sandbox inbox", group: "Customer operations", roles: ["admin", "manager"] },
  { href: "/traces", icon: "route", label: "Traces", group: "AI intelligence" },
  { href: "/analytics", icon: "chart", label: "Analytics", group: "AI intelligence", roles: ["admin", "manager"] },
  { href: "/playground", icon: "flask", label: "Chat playground", group: "AI intelligence" },
  { href: "/agent-settings", icon: "sliders", label: "Agent settings", group: "AI intelligence", roles: ["admin", "manager"] },
  { href: "/knowledge", icon: "book", label: "Knowledge base", group: "Knowledge" },
  { href: "/knowledge/search", icon: "search", label: "Retrieval playground", group: "Knowledge" },
  { href: "/knowledge/websites", icon: "globe", label: "Website sources", group: "Knowledge", roles: ["admin", "manager"] },
  { href: "/mcp-access", icon: "key", label: "MCP access", group: "Developer tools" },
  { href: "/integrations", icon: "plug", label: "Integrations", group: "Developer tools", roles: ["admin", "manager"] },
  { href: "/members", icon: "users", label: "Members", group: "Administration" },
  { href: "/customization", icon: "send", label: "Chat widget", group: "Administration", roles: ["admin"] },
];

/** The most specific nav entry for a path ("/inbox/123" belongs to "Inbox"). */
export function pageGroup(path: string): NavGroup | undefined {
  return NAV.filter((i) => path === i.href || path.startsWith(`${i.href}/`))
    .sort((a, b) => b.href.length - a.href.length)[0]?.group;
}

export function pageLabel(path: string): string | undefined {
  return NAV.filter((i) => path === i.href || path.startsWith(`${i.href}/`))
    .sort((a, b) => b.href.length - a.href.length)[0]?.label;
}
