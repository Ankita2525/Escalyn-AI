"use client";

import { useEffect, useState } from "react";
import { api, type KnowledgeDocument, type SearchResponse } from "@/lib/api";
import { citationLocation } from "@/lib/knowledge";
import { useWorkspace } from "@/lib/workspace";

const REASONS: Record<string, string> = {
  no_matching_content: "Nothing in the permitted documents matched.",
  below_evidence_threshold: "Some text was found, but none of it is strong enough to answer from.",
};

export default function RetrievalPlayground() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [form, setForm] = useState({
    query: "", audience: "staff", mode: "hybrid", top_k: 5, source_type: "", document_id: "",
    tag: "",
  });
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<KnowledgeDocument[]>("/documents", { token, tenantId })
      .then(setDocuments)
      .catch((e: Error) => setError(e.message));
  }, [token, tenantId]);

  const set = (key: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm({ ...form, [key]: key === "top_k" ? Number(e.target.value) : e.target.value });
  const tags = [...new Set(documents.flatMap((d) => d.tags))].sort();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    setResponse(null);
    const { source_type, document_id, tag, ...rest } = form;
    try {
      setResponse(
        await api<SearchResponse>("/knowledge/search", {
          method: "POST", token, tenantId,
          body: {
            ...rest,
            source_types: source_type ? [source_type] : [],
            document_ids: document_id ? [document_id] : [],
            tags: tag ? [tag] : [],
          },
        }),
      );
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-[1100px]">
      <p className="eyebrow">Knowledge</p>
      <h1 className="mt-1">Retrieval playground</h1>
      <p className="mt-1 text-sm text-slate-600">
        Shows what the search finds. It does not write an answer: use the chat playground for that.
      </p>
      <form className="card mt-6 grid gap-3 sm:grid-cols-3" onSubmit={submit}>
        <label className="text-sm sm:col-span-3">
          Question
          <input className="input mt-1" required maxLength={1000} value={form.query}
            onChange={set("query")} />
        </label>
        <label className="text-sm">
          Audience
          <select className="input mt-1" value={form.audience} onChange={set("audience")}>
            <option value="staff">Staff (public and internal)</option>
            <option value="public">Customer preview (public only)</option>
          </select>
        </label>
        <label className="text-sm">
          Search method
          <select className="input mt-1" value={form.mode} onChange={set("mode")}>
            <option value="hybrid">Hybrid (RRF)</option>
            <option value="vector">Vector only</option>
            <option value="keyword">Keyword only</option>
          </select>
        </label>
        <label className="text-sm">
          Results
          <select className="input mt-1" value={form.top_k} onChange={set("top_k")}>
            {[3, 5, 10].map((k) => <option key={k}>{k}</option>)}
          </select>
        </label>
        <label className="text-sm">
          File type
          <select className="input mt-1" value={form.source_type} onChange={set("source_type")}>
            <option value="">Any</option>
            {["pdf", "txt", "md", "csv"].map((t) => <option key={t}>{t}</option>)}
          </select>
        </label>
        <label className="text-sm">
          Document
          <select className="input mt-1" value={form.document_id} onChange={set("document_id")}>
            <option value="">Any</option>
            {documents.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
          </select>
        </label>
        <label className="text-sm">
          Tag
          <select className="input mt-1" value={form.tag} onChange={set("tag")}>
            <option value="">Any</option>
            {tags.map((t) => <option key={t}>{t}</option>)}
          </select>
        </label>
        <button className="btn sm:col-span-3" disabled={busy}>
          {busy ? "Searching…" : "Search"}
        </button>
      </form>
      {error && <p role="alert" className="error mt-3">{error}</p>}

      {response && (
        <section aria-live="polite" className="mt-6 space-y-4">
          {response.simulated_embeddings && (
            <p className="card border-amber-400 bg-amber-50 text-sm">
              <strong>Deterministic simulation:</strong> test embeddings are active, so semantic
              results are not meaningful.
            </p>
          )}
          <div className={`card ${response.sufficient ? "border-green-500" : "border-amber-500"}`}>
            <h2 className="font-semibold">
              {response.sufficient ? "Sufficient evidence" : "Insufficient evidence"}
            </h2>
            {!response.sufficient && (
              <p className="text-sm">
                {REASONS[response.abstain_reason ?? ""]} An agent must not answer from this.
              </p>
            )}
            <ol className="mt-2 space-y-2 text-sm">
              {response.citations.map((c) => (
                <li key={c.chunk_id}>
                  <span className="font-medium">[{c.ref}] {c.document_title}</span>{" "}
                  <span className="text-slate-600">{citationLocation(c)}</span>
                </li>
              ))}
            </ol>
          </div>
          {response.results.length > 0 && <h2 className="font-semibold">All candidates</h2>}
          {response.results.map((r, i) => (
            <article key={r.chunk_id} className="card text-sm">
              <p className="font-medium">
                {i + 1}. {r.document_title} (v{r.version})
                {r.section_path && ` · ${r.section_path}`}
              </p>
              <p className="mt-1 text-xs text-slate-600">
                {r.visibility} · {r.supports ? "passes evidence check" : "too weak to cite"} · RRF{" "}
                {r.score.toFixed(4)} · vector rank {r.vector_rank ?? "none"} · keyword rank{" "}
                {r.keyword_rank ?? "none"} · similarity {r.similarity?.toFixed(3) ?? "n/a"} · word
                coverage {Math.round(r.coverage * 100)}%
              </p>
              {/* Document text is untrusted: React renders it as plain text, never as HTML. */}
              <p className="mt-2 whitespace-pre-wrap break-words">{r.content}</p>
            </article>
          ))}
          <p className="text-xs text-slate-600">Embedding model: {response.embedding_model}</p>
        </section>
      )}
    </div>
  );
}
