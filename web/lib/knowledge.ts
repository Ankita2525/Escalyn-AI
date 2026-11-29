import type { CitationOut, KnowledgeDocument } from "./api";

/** True while the worker still has something to do, so the page should keep polling. */
export const isPending = (d: KnowledgeDocument) =>
  d.job?.status === "queued" || d.job?.status === "running";

export function statusLabel(d: KnowledgeDocument): { text: string; tone: "ok" | "wait" | "bad" } {
  const live = d.searchable_version;
  const serving = live === null ? "" : ` (v${live} searchable)`;
  if (isPending(d)) {
    const retry = d.job!.status === "queued" && d.job!.attempts > 0;
    const verb = retry
      ? `Retrying, attempt ${d.job!.attempts + 1} of ${d.job!.max_attempts}`
      : d.job!.status === "running"
        ? "Processing"
        : "Queued";
    return { text: verb + serving, tone: "wait" };
  }
  if (d.job?.status === "failed") return { text: `Failed${serving}`, tone: "bad" };
  if (live !== null) return { text: `Ready, v${live}`, tone: "ok" };
  return { text: "Not searchable", tone: "bad" };
}

export function citationLocation(c: CitationOut): string {
  return [
    `v${c.version}`,
    c.section_path,
    c.page && !c.section_path.startsWith("Page ") ? `page ${c.page}` : "",
    c.row ? `row ${c.row}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}
