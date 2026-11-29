"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "@/components/icons";
import { EmptyState, PageHeader, Pill } from "@/components/ui";
import { api, type DocumentDetail, type KnowledgeDocument } from "@/lib/api";
import { isPending, statusLabel } from "@/lib/knowledge";
import { useWorkspace } from "@/lib/workspace";

const ACCEPT = ".pdf,.txt,.md,.markdown,.csv";

export default function Knowledge() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const canEdit = membership.role !== "operator";
  const [documents, setDocuments] = useState<KnowledgeDocument[] | null>(null);
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const detailId = useRef<string | null>(null);

  const load = useCallback(
    () =>
      api<KnowledgeDocument[]>("/documents", { token, tenantId }).then((list) => {
        setDocuments(list);
        const id = detailId.current;
        if (!id) return;
        return api<DocumentDetail>(`/documents/${id}`, { token, tenantId }).then((next) => {
          if (detailId.current === id) setDetail(next);
        });
      }),
    [token, tenantId],
  );

  useEffect(() => {
    load().catch((e: Error) => setError(e.message));
  }, [load]);

  // Poll only while the worker has pending jobs. Each response schedules the next poll.
  const pending = documents?.some(isPending) ?? false;
  useEffect(() => {
    if (!pending) return;
    const timer = setTimeout(() => load().catch((e: Error) => setError(e.message)), 2000);
    return () => clearTimeout(timer);
  }, [pending, documents, load]);

  async function act(action: () => Promise<unknown>): Promise<boolean> {
    setError("");
    setBusy(true);
    try {
      await action();
      await load();
      return true;
    } catch (e) {
      setError((e as Error).message);
      await load().catch(() => {});
      return false;
    } finally {
      setBusy(false);
    }
  }
  const call = (path: string, method: string, body?: unknown) => () =>
    api(path, { method, body, token, tenantId });

  async function toggleDetail(id: string) {
    const next = detailId.current === id ? null : id;
    detailId.current = next;
    setDetail(null);
    if (next) await act(async () => {});
  }

  const docs = documents ?? [];
  const searchable = docs.filter((d) => d.searchable_version !== null).length;
  const internal = docs.filter((d) => d.visibility === "internal").length;
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader eyebrow="Knowledge" title="Knowledge base"
        actions={<>
          {canEdit && (
            <Link href="/knowledge/websites" className="btn-secondary inline-flex items-center gap-1.5"><Icon name="globe" />Import from a website</Link>
          )}
          <Link href="/knowledge/search" className="btn-secondary inline-flex items-center gap-1.5"><Icon name="search" />Test retrieval</Link>
        </>}>
        <strong>Public</strong> documents may be quoted to customers. <strong>Internal</strong> documents are for staff only,
        and every upload starts as internal until you change it.
      </PageHeader>
      {error && <p role="alert" className="error mb-3">{error}</p>}

      <dl className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[["Documents", docs.length], ["Searchable", searchable], ["Staff only", internal], ["Customer-facing", docs.length - internal]].map(([k, v]) => (
          <div key={k} className="card !py-3"><dt className="text-xs font-bold uppercase tracking-wider text-slate-600">{k}</dt>
            <dd className="font-display mt-1 text-3xl leading-none">{documents ? v : "…"}</dd></div>
        ))}
      </dl>

      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="min-w-0 space-y-3">
          {!documents ? (
            <p className="text-sm text-slate-600">Loading…</p>
          ) : docs.length === 0 ? (
            <div className="card"><EmptyState icon="book" title="No documents yet">
              Upload a PDF, text, Markdown or CSV file. It stays staff-only until you decide to publish it.</EmptyState></div>
          ) : (
            <ul className="space-y-3">
              {docs.map((d) => {
                const status = statusLabel(d);
                const open = detail?.id === d.id;
                const problem = d.latest?.error ?? d.job?.last_error;
                return (
                  <li key={d.id} className="card !p-0 overflow-hidden">
                    <div className="flex flex-wrap items-start gap-3 p-4">
                      <span aria-hidden="true" className="grid h-11 w-11 shrink-0 place-items-center rounded-lg bg-slate-100 text-[11px] font-bold uppercase text-slate-700">{d.source_type.slice(0, 4)}</span>
                      <div className="min-w-0 flex-1">
                        <p className="font-display text-lg leading-tight">{d.title}</p>
                        <p className="mt-0.5 text-xs text-slate-600">
                          {d.source_type.toUpperCase()}{d.tags.length > 0 && ` · ${d.tags.join(", ")}`} · updated {new Date(d.updated_at).toLocaleDateString()}
                        </p>
                        <div className="mt-2 flex flex-wrap items-center gap-2">
                          <Pill tone={status.tone === "ok" ? "good" : status.tone === "bad" ? "bad" : "warn"}
                            icon={status.tone === "ok" ? "check" : status.tone === "bad" ? "alert" : "clock"}>{status.text}</Pill>
                          <Pill tone={d.visibility === "public" ? "brand" : "neutral"} icon={d.visibility === "public" ? "eye" : "lock"}>
                            {d.visibility === "public" ? "Public · customer-facing" : "Internal · staff only"}
                          </Pill>
                        </div>
                        {status.tone !== "ok" && problem && <p className="mt-2 max-w-xl text-xs text-red-700">{problem}</p>}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-sm">
                        {d.source_type === "web" ? (
                          // Website pages are published only through the admin review.
                          canEdit && <Link href="/knowledge/websites" className="font-semibold text-indigo-700 underline">Review on Website sources</Link>
                        ) : canEdit ? (
                          <select aria-label={`Visibility of ${d.title}`} value={d.visibility} disabled={busy}
                            className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm"
                            onChange={(e) => {
                              const value = e.target.value;
                              if (value === "public" && !window.confirm(`Let customers see "${d.title}"?`)) return;
                              act(call(`/documents/${d.id}`, "PATCH", { visibility: value }));
                            }}>
                            <option value="internal">internal</option>
                            <option value="public">public</option>
                          </select>
                        ) : null}
                        <button className="btn-secondary !px-3 !py-1.5" aria-expanded={open} onClick={() => toggleDetail(d.id)}>Versions</button>
                        {canEdit && (
                          <>
                            <button className="btn-secondary !px-3 !py-1.5" disabled={busy || isPending(d)}
                              onClick={() => act(call(`/documents/${d.id}/reindex`, "POST"))}>Re-index</button>
                            <button className="rounded-md px-3 py-1.5 text-sm font-medium text-red-700 hover:bg-red-50 disabled:opacity-50" disabled={busy}
                              onClick={() => {
                                if (!window.confirm(`Delete "${d.title}"? This cannot be undone.`)) return;
                                if (detailId.current === d.id) { detailId.current = null; setDetail(null); }
                                act(call(`/documents/${d.id}`, "DELETE"));
                              }}>Delete</button>
                          </>
                        )}
                      </div>
                    </div>
                    {open && (
                      <div className="border-t border-slate-200 bg-slate-100 p-4 text-sm">
                        <ul className="space-y-1">
                          {detail.versions.map((v) => (
                            <li key={v.version}>
                              <strong>v{v.version}</strong> · {v.status} · {v.filename} · {v.chunk_count} chunks ·{" "}
                              {new Date(v.created_at).toLocaleString()}
                              {v.error && <span className="text-red-700"> · {v.error}</span>}
                            </li>
                          ))}
                        </ul>
                        {canEdit && d.source_type === "web" && (
                          <p className="mt-3 text-xs text-slate-600">Website pages are updated by importing the page again.</p>
                        )}
                        {canEdit && d.source_type !== "web" && (
                          <label className="mt-3 block">
                            Upload a new version (.{d.source_type})
                            <input type="file" className="input mt-1 max-w-sm" disabled={busy}
                              accept={d.source_type === "md" ? ".md,.markdown" : `.${d.source_type}`}
                              onChange={async (e) => {
                                const input = e.currentTarget;
                                const file = input.files?.[0];
                                if (!file) return;
                                const body = new FormData();
                                body.append("file", file);
                                await act(call(`/documents/${d.id}/versions`, "POST", body));
                                input.value = "";
                              }} />
                          </label>
                        )}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="space-y-4 xl:sticky xl:top-20">
        {canEdit && (
          <form className="card space-y-3"
            onSubmit={async (e) => {
              e.preventDefault();
              const form = e.currentTarget;
              const body = new FormData(form);
              if (await act(call("/documents", "POST", body))) form.reset();
            }}>
            <h2 className="font-display flex items-center gap-2 text-xl"><Icon name="file" className="h-[18px] w-[18px] text-indigo-700" />Add a document</h2>
            <label className="block rounded-xl border-2 border-dashed border-slate-300 p-4 text-center text-sm hover:border-indigo-400">
              <span className="block font-medium">Choose a file</span>
              <span className="block text-xs text-slate-600">PDF, TXT, Markdown or CSV, up to 5 MB</span>
              <input name="file" type="file" accept={ACCEPT} required className="input mt-3 text-xs" aria-label="File (PDF, TXT, Markdown or CSV, up to 5 MB)" />
            </label>
            <label className="block text-sm">Title (optional)
              <input name="title" maxLength={200} className="input mt-1" /></label>
            <label className="block text-sm">Tags (comma separated)
              <input name="tags" maxLength={500} className="input mt-1" /></label>
            <label className="block text-sm">Visibility
              <select name="visibility" defaultValue="internal" className="input mt-1">
                <option value="internal">Internal (staff only)</option>
                <option value="public">Public (customer facing)</option>
              </select></label>
            <button className="btn w-full" disabled={busy}>{busy ? "Working…" : "Upload"}</button>
          </form>
        )}
        <section aria-label="Related workflows" className="card space-y-3 text-sm">
          <h2 className="font-display text-xl">From source to answer</h2>
          <ol className="space-y-3">
            {canEdit && (
              <li className="flex gap-3"><Icon name="globe" className="mt-0.5 h-4 w-4 text-indigo-700" />
                <span><Link href="/knowledge/websites" className="font-semibold text-indigo-700 underline">Import pages from a website</Link>
                  <span className="block text-slate-600">Fetched pages stay staff-only until an admin reviews and publishes them.</span></span></li>
            )}
            <li className="flex gap-3"><Icon name="search" className="mt-0.5 h-4 w-4 text-indigo-700" />
              <span><Link href="/knowledge/search" className="font-semibold text-indigo-700 underline">Test retrieval</Link>
                <span className="block text-slate-600">See which passages the assistant would cite, and when it would abstain.</span></span></li>
          </ol>
        </section>
        </div>
      </div>
    </div>
  );
}
