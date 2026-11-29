import { fillDays } from "@/lib/analytics";

/** Conversations per recorded day. Only days with data (and the explicit zero days between them)
 * are drawn: no date outside the recorded range is invented. Bars stretch to the available
 * width; with few days each bar is labelled, with many the labels are dropped. */
export function ActivityChart({ days, limit = 30 }: { days: [string, number][]; limit?: number }) {
  const filled = fillDays(days, limit);
  const max = Math.max(1, ...filled.map(([, n]) => n));
  const total = filled.reduce((s, [, n]) => s + n, 0);
  const labelled = filled.length <= 10;
  return (
    <div>
      <div role="img" aria-label={`Conversations started per day, ${total} in total over ${filled.length} recorded day${filled.length === 1 ? "" : "s"}`}
        className="flex h-44 items-end gap-1.5 border-b border-slate-200 pb-0">
        {filled.map(([day, n]) => (
          <div key={day} className="flex h-full min-w-[6px] max-w-[88px] flex-1 flex-col justify-end" title={`${day}: ${n}`}>
            {labelled && <span className="mb-1 text-center text-xs font-semibold tabular-nums">{n}</span>}
            <div className="w-full rounded-t" style={{ height: `${Math.max(n ? 3 : 1, (n / max) * 100 * (labelled ? .82 : 1))}%`, background: n ? "var(--accent-2)" : "var(--line-strong)" }} />
          </div>
        ))}
      </div>
      <div className="mt-1 flex gap-1.5 text-[11px] text-slate-600" aria-hidden="true">
        {filled.map(([day], i) => (
          <span key={day} className="min-w-[6px] max-w-[88px] flex-1 text-center">
            {labelled ? day.slice(5) : i === 0 || i === filled.length - 1 ? day.slice(5) : ""}
          </span>
        ))}
      </div>
      <p className="mt-2 text-xs text-slate-600">Peak {max} in a day · {total} started across {filled.length} recorded day{filled.length === 1 ? "" : "s"} (UTC)</p>
      <table className="sr-only"><caption>Conversations started per day</caption>
        <tbody>{filled.map(([d, n]) => <tr key={d}><th scope="row">{d}</th><td>{n}</td></tr>)}</tbody></table>
    </div>
  );
}

/** Two values for the same metric drawn on one shared scale, each written out in text. */
export function PairBars({ title, unit, a, b, note }: {
  title: string; unit?: string; a: { name: string; value: number | null }; b: { name: string; value: number | null }; note?: string;
}) {
  const max = Math.max(1, a.value ?? 0, b.value ?? 0);
  const row = (x: { name: string; value: number | null }, color: string) => (
    <div className="grid grid-cols-[6.5rem_minmax(0,1fr)_5.5rem] items-center gap-2 text-sm">
      <span>{x.name}</span>
      <span aria-hidden="true" className="h-3 rounded bg-slate-100">
        {x.value !== null && <span className="block h-3 rounded" style={{ width: `${(x.value / max) * 100}%`, background: color }} />}
      </span>
      <span className="text-right font-semibold tabular-nums">{x.value === null ? "not recorded" : `${x.value.toLocaleString("en-US")}${unit ?? ""}`}</span>
    </div>
  );
  return (
    <div className="rounded-xl border border-slate-200 p-3">
      <h4 className="text-xs font-bold uppercase tracking-wider text-slate-600">{title}</h4>
      <div className="mt-2 space-y-1.5">{row(a, "var(--accent-2)")}{row(b, "var(--text-muted)")}</div>
      {note && <p className="mt-2 text-xs text-slate-600">{note}</p>}
    </div>
  );
}
