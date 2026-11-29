import { Icon } from "@/components/icons";

/** Shared page furniture so every route has the same hierarchy: eyebrow, serif title, lede, actions. */
export function PageHeader({ eyebrow, title, children, actions }: {
  eyebrow?: string; title: string; children?: React.ReactNode; actions?: React.ReactNode;
}) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
      <div className="min-w-0 max-w-3xl">
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h1 className="mt-1">{title}</h1>
        {children && <div className="mt-1.5 text-sm leading-relaxed text-slate-600">{children}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

export function Panel({ title, icon, aside, children, className = "", id }: {
  title?: string; icon?: string; aside?: React.ReactNode; children: React.ReactNode; className?: string; id?: string;
}) {
  const heading = id ? `${id}-h` : undefined;
  return (
    <section aria-labelledby={heading} className={`card min-w-0 ${className}`}>
      {title && (
        <div className="mb-3 flex items-center justify-between gap-3">
          <h2 id={heading} className="font-display flex items-center gap-2 text-xl">
            {icon && <Icon name={icon} className="h-[18px] w-[18px] text-indigo-700" />}{title}
          </h2>
          {aside}
        </div>
      )}
      {children}
    </section>
  );
}

/** A purposeful empty state: icon, one sentence on what this is, and what to do next. */
export function EmptyState({ icon, title, children }: { icon: string; title: string; children?: React.ReactNode }) {
  return (
    <div className="grid place-items-center rounded-xl border border-dashed border-slate-300 px-6 py-10 text-center">
      <span aria-hidden="true" className="grid h-11 w-11 place-items-center rounded-full bg-indigo-50 text-indigo-700"
        style={{ border: "1px solid var(--accent-line)" }}><Icon name={icon} className="h-5 w-5" /></span>
      <p className="font-display mt-3 text-lg">{title}</p>
      {children && <div className="mt-1 max-w-sm text-sm text-slate-600">{children}</div>}
    </div>
  );
}

const PILL = {
  neutral: "border-slate-300 bg-slate-100 text-slate-800",
  brand: "border-indigo-300 bg-indigo-50 text-indigo-700",
  good: "border-green-600/40 bg-green-50 text-green-900",
  warn: "border-amber-400 bg-amber-50 text-amber-900",
  bad: "border-red-300 bg-red-50 text-red-900",
} as const;
export type PillTone = keyof typeof PILL;

/** Status chip: always carries words; the icon repeats the meaning so colour is never alone. */
export function Pill({ tone = "neutral", icon, children }: { tone?: PillTone; icon?: string; children: React.ReactNode }) {
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-semibold ${PILL[tone]}`}>
      {icon && <Icon name={icon} className="h-3 w-3" />}{children}
    </span>
  );
}
