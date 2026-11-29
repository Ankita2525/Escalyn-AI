/** Appearance preference: light, dark or system. public/theme-init.js runs before
 * first paint (no flash); this module is the client-side controller for the same key. */
export type ThemePref = "light" | "dark" | "system";
export const THEME_KEY = "escalyn-theme";

export function readPref(): ThemePref {
  try {
    const v = localStorage.getItem(THEME_KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

export function resolve(pref: ThemePref): "light" | "dark" {
  return pref === "system"
    ? matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"
    : pref;
}

export function applyTheme(pref: ThemePref): void {
  const resolved = resolve(pref);
  document.documentElement.setAttribute("data-theme", resolved);
  if (!location.pathname.startsWith("/widget/")) document.documentElement.style.colorScheme = resolved;
}

export function savePref(pref: ThemePref): void {
  try { localStorage.setItem(THEME_KEY, pref); } catch { /* private mode: applies for this page only */ }
  applyTheme(pref);
}
