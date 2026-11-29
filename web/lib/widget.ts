// The widget's whole view of the world. Customer-safe by construction: it imports no
// staff session, workspace or staff API module (tests/widget-boundary.test.ts enforces it).

export type WidgetConfig = {
  display_name: string;
  brand_color: string;
  welcome_message: string;
  position: "left" | "right";
  logo_text: string;
  allowed_origins: string[];
  sandbox: boolean;
  /** Public config only: the running provider is the mock. Absent = not reported. */
  simulated?: boolean;
  /** Phase 8C, public config only: voice is enabled for this shop and the service is set up. */
  voice_available?: boolean;
};
export type CustomerAction = {
  id: string;
  type: string;
  state: string;
  summary: string;
  params: { order_ref?: string; reason?: string };
  params_hash: string;
  result: { verified?: boolean; resource_ref?: string } | null;
  expires_at: string;
};
export type CustomerStatus = {
  id: string;
  status: string;
  owner_type: "ai" | "human";
  assistant_working: boolean;
};

export type Saved = { token: string; expiresAt: string; conversationId: string };
type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;
const keyFor = (publicKey: string) => `escalyn.widget.${publicKey}`;

/** Storage can be blocked in a third-party frame. The chat then lasts until reload. */
export function loadSaved(publicKey: string, store: () => Store, now = Date.now()): Saved | null {
  try {
    const raw = store().getItem(keyFor(publicKey));
    if (!raw) return null;
    const value = JSON.parse(raw) as Saved;
    if (!value.token || !value.conversationId || Date.parse(value.expiresAt) <= now) {
      store().removeItem(keyFor(publicKey));
      return null;
    }
    return value;
  } catch {
    return null;
  }
}

export function persist(publicKey: string, value: Saved | null, store: () => Store): void {
  try {
    if (value) store().setItem(keyFor(publicKey), JSON.stringify(value));
    else store().removeItem(keyFor(publicKey));
  } catch {
    // Blocked storage: keep the session in memory only.
  }
}

/** The embedding page's origin, only if the tenant allowlisted it. Never "*". */
export function trustedParent(claimed: string | null, allowed: string[]): string | null {
  return claimed && allowed.includes(claimed) ? claimed : null;
}

/** Black or white text, whichever contrasts more with the brand colour (WCAG formula). */
export function textOn(color: string): "#000000" | "#ffffff" {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const v = parseInt(color.slice(i, i + 2), 16) / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  const light = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return 1.05 / (light + 0.05) >= (light + 0.05) / 0.05 ? "#ffffff" : "#000000";
}

/** Success is claimed only from a verified record. */
export function customerActionStatus(action: Pick<CustomerAction, "state" | "result">): string {
  switch (action.state) {
    case "awaiting_confirmation":
      return "Waiting for your confirmation";
    case "awaiting_approval":
      return "Waiting for a manager to approve";
    case "proposed":
    case "authorized":
    case "executing":
      return "In progress";
    case "succeeded":
      return action.result?.verified
        ? `Completed and verified. Reference ${action.result.resource_ref}`
        : "Sent. Verification pending";
    case "unknown_outcome":
      return "We can't confirm the result yet. Our team will check it.";
    case "failed":
      return "This could not be completed";
    default:
      return "Not performed";
  }
}

export const WIDGET_MESSAGE = "escalyn:widget";

/** Parent-page commands the widget accepts (embed.js sends them, from an allowlisted origin only).
 * A command can open the widget and prepare one of these starting points. It can never send a
 * message, verify anyone, start recording or run an action. */
export const WIDGET_COMMAND = "escalyn:command";
export const SCENARIOS = ["welcome", "track", "refund", "policies", "voice", "human"] as const;
export type Scenario = (typeof SCENARIOS)[number];
export const isScenario = (v: unknown): v is Scenario => typeof v === "string" && (SCENARIOS as readonly string[]).includes(v);
export const SCENARIO_DRAFT: Partial<Record<Scenario, string>> = {
  track: "Where is my order #",
  refund: "I'd like help with a refund for order #",
  policies: "What is your return policy?",
};

export const DEFAULT_BRAND = "#d3b477"; // Champagne Gold, the product default
/** A usable brand colour: the tenant's own when it is a valid hex, otherwise the champagne default
 * (never a stale or malformed value, and never a legacy indigo). */
export const safeBrand = (color: string | null | undefined): string =>
  typeof color === "string" && /^#[0-9a-fA-F]{6}$/.test(color) ? color : DEFAULT_BRAND;
