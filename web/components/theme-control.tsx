"use client";

import { useEffect, useState } from "react";
import { applyTheme, readPref, savePref, type ThemePref } from "@/lib/theme";

const OPTIONS: { value: ThemePref; label: string; icon: React.ReactNode }[] = [
  { value: "light", label: "Light", icon: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></> },
  { value: "dark", label: "Dark", icon: <path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z" /> },
  { value: "system", label: "System", icon: <><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" /></> },
];

/** Light / Dark / System radio group. Arrow keys move and apply, as a native radio group would.
 * System follows live operating-system changes. */
export function ThemeControl() {
  const [pref, setPref] = useState<ThemePref>("system");
  useEffect(() => {
    // Read the stored choice after hydration; the server cannot know it.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setPref(readPref());
    const mq = matchMedia("(prefers-color-scheme: dark)");
    const onOs = () => { if (readPref() === "system") applyTheme("system"); };
    const onStorage = () => { setPref(readPref()); applyTheme(readPref()); };
    mq.addEventListener("change", onOs);
    window.addEventListener("storage", onStorage);
    return () => { mq.removeEventListener("change", onOs); window.removeEventListener("storage", onStorage); };
  }, []);
  const choose = (value: ThemePref) => { setPref(value); savePref(value); };
  const onKey = (e: React.KeyboardEvent, i: number) => {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = OPTIONS[(i + step + OPTIONS.length) % OPTIONS.length];
    choose(next.value);
    (e.currentTarget.parentElement?.querySelector(`[data-v="${next.value}"]`) as HTMLElement | null)?.focus();
  };
  return (
    <div className="theme-seg" role="radiogroup" aria-label="Appearance">
      {OPTIONS.map((o, i) => (
        <button key={o.value} type="button" role="radio" data-v={o.value} aria-checked={pref === o.value}
          tabIndex={pref === o.value ? 0 : -1} onClick={() => choose(o.value)} onKeyDown={(e) => onKey(e, i)}>
          <svg viewBox="0 0 24 24" aria-hidden="true">{o.icon}</svg>
          <span>{o.label}</span>
        </button>
      ))}
    </div>
  );
}
