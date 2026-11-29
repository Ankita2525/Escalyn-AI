// Server-side only (proxy.ts and the widget page). Uses no credentials.
import type { WidgetConfig } from "./widget";

export const isWidgetKey = (value: string) => /^[A-Za-z0-9_-]{4,100}$/.test(value);

export async function fetchWidgetConfig(publicKey: string): Promise<WidgetConfig | null> {
  // Inside Docker the API is reached by service name; the browser uses the public URL.
  const base =
    process.env.API_INTERNAL_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
  try {
    const res = await fetch(`${base}/api/v1/public/widget/${publicKey}/config`, {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    return res.ok ? ((await res.json()) as WidgetConfig) : null;
  } catch {
    return null;
  }
}
