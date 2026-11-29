import type { Tone } from "@/lib/system";

// Text and background pairs chosen for WCAG AA contrast (4.5:1 or better on small text).
const TONES: Record<Tone, string> = {
  good: "border-emerald-300 bg-emerald-50 text-emerald-900",
  bad: "border-red-300 bg-red-50 text-red-900",
  neutral: "border-slate-300 bg-slate-100 text-slate-800",
};
const MARK: Record<Tone, string> = { good: "●", bad: "▲", neutral: "■" };

/** A status is always written out in words; the shape only repeats it. */
export function StatusBadge({ tone, label }: { tone: Tone; label: string }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${TONES[tone]}`}>
      <span aria-hidden="true">{MARK[tone]}</span>
      {label}
    </span>
  );
}

export function Field({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap justify-between gap-x-4 gap-y-0.5 border-t border-slate-100 py-1.5 first:border-t-0">
      <dt className="text-slate-600">{name}</dt>
      <dd className="min-w-0 break-words text-right font-medium">{children}</dd>
    </div>
  );
}
