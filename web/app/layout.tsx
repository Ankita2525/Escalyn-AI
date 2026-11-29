import type { Metadata } from "next";
import { headers } from "next/headers";
import "./globals.css";

export const metadata: Metadata = {
  // Each dashboard section sets its own title through this template (WCAG 2.4.2).
  title: { default: "Escalyn AI", template: "%s · Escalyn AI" },
  description: "Customer experience and business workflow automation",
};

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // The widget route has a strict, nonce-based CSP (proxy.ts); the same nonce lets the tiny
  // appearance script (a static file, no inline HTML) run there. Other routes have no x-nonce header.
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        {/* Runs before first paint so the stored or system theme is applied without a flash. */}
        {/* eslint-disable-next-line @next/next/no-sync-scripts -- must block rendering to avoid a theme flash */}
        <script src="/theme-init.js" nonce={nonce} />
      </head>
      <body>{children}</body>
    </html>
  );
}
