import type { Metadata } from "next";

export const metadata: Metadata = { title: "MCP access" };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
