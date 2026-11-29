/** The Escalyn mark: an open ring (a conversation) closed by a bar (the resolution), with a
 * verification dot. Original artwork; colours come from theme tokens. */
export function BrandMark({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden="true">
      <path d="M26.5 16A10.5 10.5 0 1 0 22.75 24.04" fill="none" strokeWidth="3.2" strokeLinecap="round" style={{ stroke: "var(--accent)" }} />
      <path d="M6.2 16h20.3" fill="none" strokeWidth="3.2" strokeLinecap="round" style={{ stroke: "var(--accent-2)" }} />
      <circle cx="22.75" cy="24.04" r="2.6" style={{ fill: "var(--jade)" }} />
    </svg>
  );
}

export function Brand() {
  return (
    <span className="inline-flex items-center gap-2">
      <BrandMark />
      <span className="font-display text-xl">Escalyn</span>
    </span>
  );
}
