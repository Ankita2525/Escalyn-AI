# The RAG pipeline (Phase 2)

## In plain words
An AI model does not know your shop's rules. RAG (retrieval-augmented generation) means:
**find the right paragraphs first, then let the model answer only from them.**
Phase 2 builds the finding half. Nothing writes answers yet.

Think of a librarian:
1. **Intake** - you hand over a file. It is checked and stored, and a to-do ticket is created.
2. **Preparation** - a back-room worker reads it, cuts it into short passages that keep their
   headings, and gives each passage a "meaning fingerprint" (an embedding).
3. **Search** - a question is searched two ways: by **meaning** ("send back" finds "returns")
   and by **exact words** (finds "E42"). The two result lists are merged.
4. **Honesty** - if nothing is good enough, the system says so instead of guessing.
5. **Permissions** - customers can only ever search shelves marked public.

## Implementation

    upload -> validate -> [document, version(bytes), job] one transaction
    worker: claim_job -> parse (child process) -> chunk -> embed -> publish (one transaction)
    query:  embed -> vector top 20 + keyword top 20 (same permission WHERE) -> RRF -> top K
            -> evidence gate -> citations

| Stage | File | Key points |
|---|---|---|
| Validate | `files.py`, `limits.py` | Body cap before parsing; extension + content check (MIME ignored); `%PDF-` magic; UTF-8, no NUL; path/control/bidi characters in names rejected; SHA-256 of bytes |
| Dedupe | `documents.py` | Per tenant, against live or pending versions. `pg_advisory_xact_lock(hash)` closes the check-then-insert race |
| Parse | `parsers.py` | Deterministic. Markdown heading path (code fences ignored), PDF per page, CSV one block per row (FAQ aware). Child process with timeout; page/char/row caps |
| Chunk | `chunker.py` | Never crosses a section. 220 estimated tokens, 40 overlap, 1500 chars. Paragraph, then sentence, then word, then characters |
| Embed | `embeddings.py` | FastEmbed `bge-small-en-v1.5`, 384-d, ONNX on CPU. Embeds `title > section` + text. `passage_embed` vs `query_embed` |
| Queue | `0002` `claim_job`, `worker.py` | `FOR UPDATE SKIP LOCKED`; lease + heartbeat; max 3 attempts; backoff 5s, 10s; parse errors never retried |
| Publish | `worker.publish` | Lock document, then job; verify ownership; delete old chunks + insert new + move pointer atomically |
| Retrieve | `retrieval.py` | pgvector cosine (HNSW, iterative scan); Postgres FTS with OR + `ts_rank_cd`; RRF k=60 |
| Gate | `retrieval.py` | A passage supports an answer if similarity >= threshold or it covers >= 75% of query lexemes |
| Cite | `Citation` | Title, version, section, page/row and a snippet snapshot (chunk ids change on re-index) |

## Interview questions

**Why hybrid?** Vectors catch paraphrases but blur exact tokens (error codes, SKUs). Keyword
search is the reverse. Their failures differ, so combining them helps. Measure it with
`make eval` before claiming it: hybrid is not automatically better on every metric.

**Why RRF?** Cosine similarity and `ts_rank_cd` are on unrelated scales. RRF uses only ranks:
`sum 1/(60 + rank)`. No score normalisation, no training data. The cost: it ignores how much
better rank 1 was than rank 2, which is why the evidence gate uses raw signals instead of the
RRF score.

**Why is the gate separate from ranking?** Search always returns *something*. Ranking says
"best available", not "good enough". The 0.65 similarity default is an uncalibrated guess until
`make eval` shows the score distributions. A small embedding model cannot separate every
unanswerable question, so Phase 3 must also let the agent say the passages do not answer it.

**The filtered-HNSW trap?** HNSW finds nearest neighbours first; `WHERE tenant_id = ...` then
discards rows, so you can get fewer than K or none. pgvector 0.8 iterative scans keep walking
the graph until LIMIT is satisfied. Alternatives: exact search, partitions, partial indexes.
At demo size Postgres may use an exact scan anyway.

**Why OR instead of `websearch_to_tsquery`?** That joins words with AND, so one extra word in a
natural question gives zero results. Postgres FTS ranking is not BM25 (no IDF); say so.

**How can stale chunks not exist?** Invariant: `chunks` holds only the current version of live
documents. Version switch and delete are single transactions. The query also checks
`current_version_id` and `deleted_at`. Old workers are fenced.

**Why not trust the heartbeat alone?** A paused worker can wake after its lease was given away.
So every write re-checks `locked_by` under a row lock (fencing). Processing is at-least-once;
publishing is effectively once.

**Where are permissions enforced?** (1) SQL `WHERE` in both searches and hydration,
(2) restrictive RLS that fails closed unless the transaction is marked staff, (3) `retrieve()`
can only narrow the audience. Filtering after the LLM would be too late. Visibility is copied
to chunks and a composite FK with `ON UPDATE CASCADE` stops it drifting.

**Does the wrapper stop prompt injection?** No wrapper does. `format_evidence_for_prompt`
JSON-encodes document text so it cannot close the delimiter. The real defence arrives in
Phases 3 and 4: retrieved text gets no tool authority and a deterministic policy engine gates
actions.

**Why a Postgres queue?** The job is created in the same transaction as the upload, so there is
no "saved but never queued" gap. No extra service. It would not suit very high throughput.

**Why store files in Postgres?** At 5 MB maximum: atomic with metadata, tenant-isolated by RLS,
no shared volume, no path traversal. At scale, use object storage.
