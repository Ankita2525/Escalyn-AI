import { NextResponse, type NextRequest } from "next/server";
import { widgetCsp } from "@/lib/csp";
import { fetchWidgetConfig, isWidgetKey } from "@/lib/widget-server";

export const config = { matcher: "/widget/:path*" };
export const WIDGET_PERMISSIONS =
  "microphone=(self), camera=(), geolocation=(), payment=(), usb=(), display-capture=()";

/** Per-tenant framing rules for the widget. If the configuration cannot be read, nobody
 * may embed it. */
export async function proxy(request: NextRequest) {
  const key = request.nextUrl.pathname.split("/")[2] ?? "";
  const tenant = isWidgetKey(key) ? await fetchWidgetConfig(key) : null;
  const nonce = btoa(crypto.randomUUID());
  const csp = widgetCsp({
    nonce,
    apiOrigin: new URL(process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").origin,
    allowedOrigins: tenant?.allowed_origins ?? [],
    dev: process.env.NODE_ENV === "development",
  });
  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp); // Next.js adds the nonce to its scripts
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", csp);
  response.headers.set("Cache-Control", "no-store");
  // Phase 8C: the widget may use the microphone for its own origin (push-to-talk), nothing
  // else; the embedding page must also delegate it (embed.js data-allow-microphone).
  response.headers.set("Permissions-Policy", WIDGET_PERMISSIONS);
  return response;
}
