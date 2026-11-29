import type { NextConfig } from "next";

const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  // `pnpm dev` only: the demo storefront is opened on 127.0.0.1 so it is a different origin.
  allowedDevOrigins: ["127.0.0.1"],
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        ],
      },
      {
        // Everything except the widget refuses to be framed. The widget's per-tenant
        // frame-ancestors policy is set in proxy.ts.
        source: "/((?!widget/).*)",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
        ],
      },
      {
        // Phase 8C: the dashboard and other pages never use the microphone.
        source: "/((?!widget/|store).*)",
        headers: [
          { key: "Permissions-Policy", value: "microphone=(), camera=(), geolocation=()" },
        ],
      },
      {
        // The demo shop page embeds the widget and delegates the microphone to it. A frame can
        // only inherit a feature its parent document has, so the shop page needs `self` too
        // (its own scripts never request the microphone; the widget's iframe does).
        source: "/store",
        headers: [
          {
            key: "Permissions-Policy",
            value: `microphone=(self "${process.env.WIDGET_ORIGIN ?? "http://localhost:3000"}"), camera=(), geolocation=()`,
          },
        ],
      },
    ];
  },
};

export default config;
