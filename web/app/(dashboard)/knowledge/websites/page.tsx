"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import {
  type CrawlDetail,
  type CrawlJob,
  type ReviewState,
  type WebPage,
  type WebPageDetail,
  isActive,
  jobLabel,
  outcomeLabel,
  progress,
  REVIEW_LABELS,
  reviewActions,
  reviewedHash,
  SIGNAL_LABELS,
} from "@/lib/crawl";
import { useWorkspace } from "@/lib/workspace";

const TONES = {
  ok: "bg-green-100 text-green-900",
  wait: "bg-amber-100 text-amber-900",
  bad: "bg-red-100 text-red-900",
};
const REVIEW_TONES: Record<ReviewState, string> = {
  unreviewed: "bg-slate-100 text-slate-800",
  published: "bg-green-100 text-green-900",
  update_pending: "bg-amber-100 text-amber-900",
  rejected: "bg-red-100 text-red-900",
};
const FILTERS: { value: ReviewState | ""; label: string }[] = [
  { value: "", label: "All pages" },
  { value: "unreviewed", label: "Awaiting review" },
  { value: "update_pending", label: "Changed since publication" },
  { value: "published", label: "Published" },
  { value: "rejected", label: "Rejected" },
];

export default function Websites() {
  const { membership } = useWorkspace();
  if (membership.role === "operator") {
    return (
      <div className="mx-auto max-w-5xl">
        <p className="eyebrow">Knowledge</p>
      <h1 className="mt-1">Website sources</h1>
        <p className="card mt-6 text-sm">Only admins and managers can manage website sources.</p>
      </div>
    );
  }
  return <WebsiteSources />;
}

function WebsiteSources() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const role = membership.role;
  const [jobs, setJobs] = useState<CrawlJob[] | null>(null);
  const [pages, setPages] = useState<WebPage[] | null>(null);
  const [job, setJob] = useState<CrawlDetail | null>(null);
  const [page, setPage] = useState<WebPageDetail | null>(null);
  const [filter, setFilter] = useState<ReviewState | "">("");
  const [mode, setMode] = useState<"page" | "site">("page");
  const [ack, setAck] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const jobId = useRef<string | null>(null);
  const pageId = useRef<string | null>(null);

  const load = useCallback(() => {
    const opts = { token, tenantId };
    const query = filter ? `?state=${filter}` : "";
    return Promise.all([
      api<CrawlJob[]>("/knowledge/crawls", opts),
      api<WebPage[]>(`/knowledge/web-pages${query}`, opts),
    ]).then(([nextJobs, nextPages]) => {
      setJobs(nextJobs);
      setPages(nextPages);
      const j = jobId.current;
      const p = pageId.current;
      return Promise.all([
        j && api<CrawlDetail>(`/knowledge/crawls/${j}`, opts).then((next) => {
          if (jobId.current === j) setJob(next);
        }),
        p && api<WebPageDetail>(`/knowledge/web-pages/${p}`, opts).then((next) => {
          if (pageId.current === p) setPage(next);
        }),
      ]);
    });
  }, [token, tenantId, filter]);

  useEffect(() => {
    load().catch((e: Error) => setError(e.message));
  }, [load]);

  // Poll while a crawl is running, or while pages are still being indexed.
  const pending =
    (jobs?.some(isActive) ?? false) ||
    (pages?.some((p) => p.indexing === "queued" || p.indexing === "processing") ?? false);
  useEffect(() => {
    if (!pending) return;
    const timer = setTimeout(() => load().catch((e: Error) => setError(e.message)), 2000);
    return () => clearTimeout(timer);
  }, [pending, jobs, pages, load]);

  async function act(action: () => Promise<unknown>, done = ""): Promise<boolean> {
    setError("");
    setNotice("");
    setBusy(true);
    try {
      await action();
      await load();
      if (done) setNotice(done);
      return true;
    } catch (e) {
      setError((e as Error).message);
      await load().catch(() => {});
      return false;
    } finally {
      setBusy(false);
    }
  }
  const call = (path: string, body?: unknown) => () =>
    api(path, { method: "POST", body: body ?? {}, token, tenantId });

  function openJob(id: string) {
    jobId.current = jobId.current === id ? null : id;
    setJob(null);
    if (jobId.current) act(async () => {});
  }
  function openPage(id: string) {
    pageId.current = pageId.current === id ? null : id;
    setPage(null);
    setAck(false);
    if (pageId.current) act(async () => {});
  }

  return (
    <div className="mx-auto max-w-[1200px]">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="eyebrow">Knowledge</p>
      <h1 className="mt-1">Website sources</h1>
        <Link href="/knowledge" className="text-sm text-indigo-700 underline">
          Back to documents
        </Link>
      </div>
      <p className="mt-1 text-sm text-slate-600">
        Import help pages from your own website. Imported pages stay <strong>internal</strong>{" "}
        (staff only) until an admin reviews and publishes them. Page text is treated as reference
        material only: it can never change refund, cancellation, verification or approval rules.
      </p>
      {error && <p role="alert" className="error mt-3">{error}</p>}
      {notice && <p role="status" className="mt-3 text-sm text-green-800">{notice}</p>}

      <form
        className="card mt-6 grid gap-3 sm:grid-cols-4"
        aria-label="Import from a website"
        onSubmit={async (e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const data = new FormData(form);
          const body: Record<string, unknown> = { url: String(data.get("url") ?? "").trim(), mode };
          if (mode === "site") {
            body.max_pages = Number(data.get("max_pages"));
            body.max_depth = Number(data.get("max_depth"));
          }
          if (await act(call("/knowledge/crawls", body), "Import queued.")) form.reset();
        }}
      >
        <label className="text-sm sm:col-span-4">
          Page address (https://…)
          <input name="url" type="url" required maxLength={2048} inputMode="url"
            placeholder="https://help.example.com/returns" className="input mt-1" />
        </label>
        <fieldset className="text-sm sm:col-span-2">
          <legend>What to import</legend>
          <label className="mr-4 inline-flex items-center gap-1">
            <input type="radio" name="mode" value="page" checked={mode === "page"}
              onChange={() => setMode("page")} /> This page only
          </label>
          <label className="inline-flex items-center gap-1">
            <input type="radio" name="mode" value="site" checked={mode === "site"}
              onChange={() => setMode("site")} /> Linked pages on the same site
          </label>
        </fieldset>
        {mode === "site" && (
          <>
            <label className="text-sm">
              Max pages
              <input name="max_pages" type="number" min={1} max={50} defaultValue={10}
                className="input mt-1" />
            </label>
            <label className="text-sm">
              Link depth
              <input name="max_depth" type="number" min={0} max={2} defaultValue={1}
                className="input mt-1" />
            </label>
          </>
        )}
        <p className="text-xs text-slate-600 sm:col-span-3">
          Only public http(s) addresses. Never leaves the starting site, follows robots.txt, runs
          no scripts and submits no forms.
        </p>
        <button className="btn self-end" disabled={busy}>{busy ? "Working…" : "Import"}</button>
      </form>

      <h2 className="mt-8 text-lg font-semibold">Imports</h2>
      {!jobs ? (
        <p className="mt-2 text-sm text-slate-600">Loading…</p>
      ) : jobs.length === 0 ? (
        <p className="card mt-2 text-sm">No imports yet.</p>
      ) : (
        <ul className="mt-2 space-y-2">
          {jobs.map((j) => {
            const label = jobLabel(j);
            const p = progress(j);
            const open = job?.id === j.id;
            return (
              <li key={j.id} className="card">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <p className="break-all font-medium">{j.start_url}</p>
                    <p className="text-xs text-slate-600">
                      {j.mode === "page" ? "Single page" : `Up to ${j.max_pages} pages, depth ${j.max_depth}`}
                      {" · "}{new Date(j.created_at).toLocaleString()}
                    </p>
                  </div>
                  <span className={`rounded px-2 py-0.5 text-sm ${TONES[label.tone]}`}>{label.text}</span>
                </div>
                <div className="mt-2" role="progressbar" aria-label={`Progress of ${j.start_url}`}
                  aria-valuemin={0} aria-valuemax={100} aria-valuenow={p.percent}>
                  <div className="h-2 rounded bg-slate-100">
                    <div className="h-2 rounded bg-indigo-600" style={{ width: `${p.percent}%` }} />
                  </div>
                </div>
                <p className="mt-1 text-xs text-slate-700">
                  {p.done} of {p.total} pages · {j.pages_new} new · {j.pages_updated} updated ·{" "}
                  {j.pages_unchanged} unchanged · {j.pages_skipped} skipped · {j.pages_failed} failed
                </p>
                {j.error && <p className="mt-1 text-xs text-red-700">{j.error}</p>}
                <div className="mt-2 flex gap-3 text-sm">
                  <button className="text-indigo-700 underline" aria-expanded={open}
                    onClick={() => openJob(j.id)}>
                    {open ? "Hide pages" : "Show pages"}
                  </button>
                  {isActive(j) && !j.cancel_requested && (
                    <button className="text-red-700 underline" disabled={busy}
                      onClick={() => act(call(`/knowledge/crawls/${j.id}/cancel`), "Cancelling.")}>
                      Cancel
                    </button>
                  )}
                </div>
                {open && (
                  <div className="mt-3 overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead>
                        <tr><th className="pb-1">Page</th><th>Depth</th><th>Result</th></tr>
                      </thead>
                      <tbody>
                        {job.pages.map((pg) => (
                          <tr key={pg.id} className="border-t border-slate-100 align-top">
                            <td className="break-all py-1 pr-3">{pg.url}</td>
                            <td className="py-1 pr-3">{pg.depth}</td>
                            <td className="py-1">
                              {outcomeLabel(pg)}
                              {pg.reason && <span className="block text-xs text-slate-600">{pg.reason}</span>}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <div className="mt-8 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-lg font-semibold">Imported pages</h2>
        <label className="text-sm">
          <span className="sr-only">Filter pages</span>
          <select value={filter} className="rounded border border-slate-300 p-1"
            onChange={(e) => setFilter(e.target.value as ReviewState | "")}>
            {FILTERS.map((f) => <option key={f.value} value={f.value}>{f.label}</option>)}
          </select>
        </label>
      </div>
      {!pages ? (
        <p className="mt-2 text-sm text-slate-600">Loading…</p>
      ) : pages.length === 0 ? (
        <p className="card mt-2 text-sm">No pages here.</p>
      ) : (
        <ul className="mt-2 space-y-2">
          {pages.map((p) => {
            const open = page?.id === p.id;
            const actions = reviewActions(role, p);
            return (
              <li key={p.id} className="card">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="font-medium">{p.title}</p>
                    <p className="break-all text-xs text-slate-600">{p.url}</p>
                    <p className="text-xs text-slate-600">
                      {p.retrieved_at && `Retrieved ${new Date(p.retrieved_at).toLocaleString()}`}
                      {p.indexing && ` · Index: ${p.indexing}`}
                      {p.duplicate_of && " · Same text as another page (not imported)"}
                    </p>
                  </div>
                  <span className={`rounded px-2 py-0.5 text-sm ${REVIEW_TONES[p.review_state]}`}>
                    {REVIEW_LABELS[p.review_state]}
                  </span>
                </div>
                {p.injection_signals.length > 0 && (
                  <p className="mt-2 rounded bg-red-50 p-2 text-xs text-red-800">
                    ⚠ Possible instructions to an AI found. Review the text before publishing.
                  </p>
                )}
                <button className="mt-2 text-sm text-indigo-700 underline" aria-expanded={open}
                  onClick={() => openPage(p.id)}>
                  {open ? "Hide review" : "Review"}
                </button>
                {open && (
                  <div className="mt-3 space-y-3 text-sm">
                    {page.injection_signals.length > 0 && (
                      <ul className="list-disc rounded bg-red-50 p-2 pl-6 text-red-800">
                        {page.injection_signals.map((s) => <li key={s}>{SIGNAL_LABELS[s] ?? s}</li>)}
                      </ul>
                    )}
                    <p className="text-xs text-slate-600">
                      HTTP {page.http_status ?? "?"} · {page.hidden_text_removed} hidden characters
                      removed{page.etag && ` · ETag ${page.etag}`}
                      {page.content_hash && ` · sha256 ${page.content_hash.slice(0, 12)}…`}
                    </p>
                    <section aria-label={page.pending_preview ? "Published text" : "Extracted text"}>
                      <h3 className="font-medium">
                        {page.pending_preview ? "Published text" : "Extracted text"}
                      </h3>
                      <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs">
                        {page.preview}
                      </pre>
                      {page.preview_truncated && <p className="text-xs text-slate-600">(Preview shortened)</p>}
                    </section>
                    {page.pending_preview && (
                      <section aria-label="New text awaiting review">
                        <h3 className="font-medium">New text awaiting review</h3>
                        <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-amber-50 p-2 text-xs">
                          {page.pending_preview}
                        </pre>
                      </section>
                    )}
                    {actions.includes("publish") && page.injection_signals.length > 0 && (
                      <label className="flex items-start gap-2">
                        <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
                        <span>I have read the text above and it is safe to show customers.</span>
                      </label>
                    )}
                    <div className="flex flex-wrap gap-3">
                      {actions.includes("publish") && (
                        <button className="btn" disabled={busy || (page.injection_signals.length > 0 && !ack)}
                          onClick={() => {
                            const what = page.pending_preview ? "the new text of" : "";
                            if (!window.confirm(`Let customers see ${what} "${page.title}"?`)) return;
                            act(call(`/knowledge/web-pages/${page.id}/publish`,
                              { content_hash: reviewedHash(page), acknowledge_signals: ack }),
                            "Published.");
                          }}>
                          {page.pending_preview ? "Publish update" : "Publish to customers"}
                        </button>
                      )}
                      {actions.includes("unpublish") && (
                        <button className="text-red-700 underline" disabled={busy}
                          onClick={() => act(call(`/knowledge/web-pages/${page.id}/unpublish`), "Unpublished.")}>
                          Unpublish
                        </button>
                      )}
                      {actions.includes("reject") && (
                        <button className="text-red-700 underline" disabled={busy}
                          onClick={() => act(call(`/knowledge/web-pages/${page.id}/reject`), "Rejected.")}>
                          Reject
                        </button>
                      )}
                      {role !== "admin" && (
                        <p className="text-xs text-slate-600">Only an admin can publish pages.</p>
                      )}
                      {role === "admin" && p.indexing && p.indexing !== "ready" && !actions.includes("publish") && (
                        <p className="text-xs text-slate-600">Still indexing: publishing is available once ready.</p>
                      )}
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
