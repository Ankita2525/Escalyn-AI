"use client";

import { useEffect, useRef, useState } from "react";
import { IconShapes } from "@/components/icons";
import {
  edgeTaken, STATE_WORD, type MapEdge, type MapNode, type Stage, type StageState,
} from "@/lib/trace-map";

const COLOR: Record<StageState, string> = {
  verified: "var(--jade)", executed: "var(--accent)", rejected: "var(--amber-text)",
  failed: "var(--rose-text)", skipped: "var(--line-strong)",
};
const GLYPH: Record<StageState, string> = { verified: "✓", executed: "●", rejected: "!", failed: "✕", skipped: "" };

const R = (n: MapNode) => (n.small ? 22 : 30);

function edgePath(a: MapNode, b: MapNode, kind?: MapEdge["kind"]): string {
  if (kind === "loop") { const y = 40; return `M ${a.x} ${a.y - R(a)} C ${a.x} ${y}, ${b.x} ${y}, ${b.x} ${b.y - R(b)}`; }
  if (kind === "direct") { const y = 10; return `M ${a.x} ${a.y - R(a)} C ${a.x} ${y}, ${b.x} ${y}, ${b.x} ${b.y - R(b)}`; }
  if (kind === "escalate") {
    const down = b.y > a.y;
    return `M ${a.x} ${a.y + (down ? R(a) : -R(a))} C ${a.x} ${(a.y + b.y) / 2}, ${b.x - 60} ${b.y}, ${b.x - R(b)} ${b.y}`;
  }
  const x1 = a.x + R(a), x2 = b.x - R(b), mid = (x1 + x2) / 2;
  return `M ${x1} ${a.y} C ${mid} ${a.y}, ${mid} ${b.y}, ${x2} ${b.y}`;
}

export function stageSummary(n: MapNode, s: Stage): string {
  const parts = [`${n.label}, ${STATE_WORD[s.state]}`];
  if (s.state !== "skipped") {
    parts.push(`${s.events.length} recorded event${s.events.length === 1 ? "" : "s"}`);
    parts.push(s.durationMs === null ? "timing not recorded" : `${s.durationMs} ms`);
  }
  return parts.join(", ");
}

/** Replay position in recorded ms (null = show the whole finished run). It only changes what is
 * highlighted: it never calls the API, a model or a tool. */
export function AgentMap({ nodes, edges, stages, selected, onSelect, cursor, width, height }: {
  nodes: MapNode[]; edges: MapEdge[]; stages: Record<string, Stage>; selected: string | null;
  onSelect: (id: string) => void; cursor: number | null; width: number; height: number;
}) {
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
  const reached = (s: Stage) => cursor === null || (s.startMs !== null && s.startMs <= cursor);
  const active = (s: Stage) => cursor !== null && s.startMs !== null && s.endMs !== null && s.startMs <= cursor && cursor <= s.endMs;
  return (
    <div className="overflow-x-auto">
      <svg viewBox={`0 0 ${width} ${height}`} className="min-w-[820px] w-full" role="group"
        aria-label="Agent execution graph. Each stage is a button; select one to inspect its recorded events.">
        <defs>
          <marker id="arr" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L8 4L0 8z" fill="var(--accent-2)" /></marker>
          <marker id="arr-off" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0L8 4L0 8z" fill="var(--line-strong)" /></marker>
        </defs>
        {edges.map((e) => {
          const a = byId[e.from], b = byId[e.to];
          if (!a || !b) return null;
          const seen = (id: string) => cursor === null || (stages[id].startMs !== null && stages[id].startMs! <= cursor);
          const taken = edgeTaken(e, stages) && seen(e.from) && seen(e.to);
          return <path key={`${e.from}-${e.to}`} d={edgePath(a, b, e.kind)} fill="none"
            stroke={taken ? "var(--accent-2)" : "var(--line-strong)"} strokeWidth={taken ? 2.2 : 1.3}
            strokeDasharray={taken ? undefined : "5 5"} opacity={taken ? 1 : .6}
            markerEnd={e.kind === "sub" ? undefined : taken ? "url(#arr)" : "url(#arr-off)"} />;
        })}
        {nodes.map((n) => {
          const s = stages[n.id];
          const dim = !reached(s) ? .35 : s.state === "skipped" ? .6 : 1;
          const r = R(n);
          const sel = selected === n.id;
          return (
            <g key={n.id} className="map-node" tabIndex={0} role="button" aria-pressed={sel}
              aria-label={stageSummary(n, s)} style={{ cursor: "pointer", outline: "none" }} opacity={dim}
              onClick={() => onSelect(n.id)}
              onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(n.id); } }}>
              <circle className="ring" cx={n.x} cy={n.y} r={r + 7} fill="none" stroke="var(--focus)" strokeWidth="2.5" opacity={sel ? 1 : 0} />
              {active(s) && <circle className="map-pulse" cx={n.x} cy={n.y} r={r + 3} fill="none" stroke={COLOR[s.state]} strokeWidth="2" />}
              <circle cx={n.x} cy={n.y} r={r} fill="var(--surface-raised)" stroke={COLOR[s.state]} strokeWidth={s.state === "skipped" ? 1.8 : 2.8}
                strokeDasharray={s.state === "skipped" ? "4 4" : undefined} />
              <g transform={`translate(${n.x - 10},${n.y - 10}) scale(0.8333)`} fill="none" stroke={s.state === "skipped" ? "var(--text-faint)" : "var(--text)"}
                strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><IconShapes name={n.icon} /></g>
              {s.state !== "skipped" && (
                <g aria-hidden="true">
                  <circle cx={n.x + r * .75} cy={n.y - r * .75} r="9" fill={COLOR[s.state]} />
                  <text x={n.x + r * .75} y={n.y - r * .75 + 4} textAnchor="middle" fontSize="11" fontWeight="700" fill="var(--bg)">{GLYPH[s.state]}</text>
                </g>
              )}
              <text x={n.x} y={n.y + r + 20} textAnchor="middle" fontSize="15" fontWeight="650" fill="var(--text)">{n.label}</text>
              <text x={n.x} y={n.y + r + 37} textAnchor="middle" fontSize="12.5" fill="var(--text-muted)">
                {s.state === "skipped" ? "did not run" : s.durationMs === null ? "timing not recorded" : `${s.durationMs} ms`}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

/** Replay of recorded events: scrub, step or play. Under reduced motion there is no autoplay;
 * stepping by event still works. */
export function ReplayControls({ totalMs, marks, cursor, setCursor }: {
  totalMs: number | null; marks: number[]; cursor: number | null; setCursor: (v: number | null) => void;
}) {
  const [playing, setPlaying] = useState(false);
  const raf = useRef<number | null>(null);
  const reduce = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const cur = useRef(cursor);
  useEffect(() => { cur.current = cursor; });
  useEffect(() => () => { if (raf.current) cancelAnimationFrame(raf.current); }, []);
  if (totalMs === null || marks.length === 0) {
    return <p className="text-sm text-slate-600">Replay needs recorded timestamps, and this turn has none.</p>;
  }
  const sorted = [...new Set(marks)].sort((a, b) => a - b);
  const duration = Math.min(12000, Math.max(3000, totalMs));
  const speed = totalMs / duration;
  const stop = () => { setPlaying(false); if (raf.current) cancelAnimationFrame(raf.current); };
  const play = () => {
    if (reduce) return;
    setPlaying(true);
    let last = performance.now();
    let pos = cur.current !== null && cur.current < totalMs ? cur.current : 0;
    const tick = (t: number) => {
      pos += (t - last) * speed; last = t;
      if (pos >= totalMs) { setCursor(null); setPlaying(false); return; }
      setCursor(pos);
      raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
  };
  const step = (dir: 1 | -1) => {
    stop();
    const c = cursor ?? (dir === 1 ? -1 : totalMs + 1);
    const next = dir === 1 ? sorted.find((m) => m > c) : [...sorted].reverse().find((m) => m < c);
    setCursor(next === undefined ? (dir === 1 ? null : 0) : next);
  };
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <div className="flex items-center gap-1.5" role="group" aria-label="Replay controls">
        <button type="button" className="btn-secondary !px-3 !py-1.5" onClick={() => step(-1)} aria-label="Previous recorded event">◀</button>
        {playing
          ? <button type="button" className="btn !px-3 !py-1.5" onClick={stop}>Pause</button>
          : <button type="button" className="btn !px-3 !py-1.5" onClick={play} disabled={reduce}
            title={reduce ? "Autoplay is off because reduced motion is on. Use the step buttons." : undefined}>Replay</button>}
        <button type="button" className="btn-secondary !px-3 !py-1.5" onClick={() => step(1)} aria-label="Next recorded event">▶</button>
        <button type="button" className="btn-secondary !px-3 !py-1.5" onClick={() => { stop(); setCursor(null); }}>Show full run</button>
      </div>
      <label className="flex min-w-[12rem] flex-1 items-center gap-2 text-xs text-slate-600">
        <span className="whitespace-nowrap">Position</span>
        <input type="range" min={0} max={Math.max(totalMs, 1)} value={cursor ?? totalMs} className="w-full accent-[var(--accent)]"
          aria-valuetext={cursor === null ? "End of run" : `${Math.round(cursor)} milliseconds into the recorded turn`}
          onChange={(e) => { stop(); setCursor(Number(e.target.value)); }} />
        <span className="w-24 text-right tabular-nums">{Math.round(cursor ?? totalMs)} / {totalMs} ms</span>
      </label>
      <p className="basis-full text-xs text-slate-600">
        Replay only highlights events that were already recorded. It does not call a model, run a tool or change anything.
        {playing ? ` Playing at ×${speed.toFixed(2)} of recorded time.` : ""}
      </p>
    </div>
  );
}
