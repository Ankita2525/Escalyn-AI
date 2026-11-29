export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type Role = "admin" | "manager" | "operator";
export type Membership = { tenant_id: string; tenant_name: string; tenant_slug: string; role: Role };
export type Me = { id: string; email: string; name: string; memberships: Membership[] };
export type Tenant = { id: string; name: string; slug: string; widget_public_key: string };
export type Member = { id: string; user_id: string; email: string; name: string; role: Role };

export type DocumentVersion = {
  version: number; status: string; error: string | null; filename: string;
  byte_size: number; chunk_count: number; created_at: string; indexed_at: string | null;
};
export type Job = { status: string; attempts: number; max_attempts: number; last_error: string | null };
export type KnowledgeDocument = {
  id: string; title: string; source_type: string; visibility: "public" | "internal";
  tags: string[]; updated_at: string; searchable_version: number | null;
  latest: DocumentVersion | null; job: Job | null;
};
export type DocumentDetail = KnowledgeDocument & { versions: DocumentVersion[] };
export type SearchResult = {
  chunk_id: string; document_id: string; document_title: string; version: number;
  section_path: string; content: string; visibility: string; score: number;
  vector_rank: number | null; keyword_rank: number | null; similarity: number | null;
  coverage: number; supports: boolean;
};
export type CitationOut = {
  ref: number; chunk_id: string; document_title: string; version: number;
  section_path: string; page: number | null; row: number | null; snippet: string;
};
export type SearchResponse = {
  sufficient: boolean; abstain_reason: string | null; citations: CitationOut[];
  results: SearchResult[]; embedding_model: string; simulated_embeddings: boolean;
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public code?: string,
  ) {
    super(message);
  }
}

type Options = { method?: string; body?: unknown; token?: string | null; tenantId?: string | null };

export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const headers: Record<string, string> = {};
  // For FormData the browser sets the multipart Content-Type (with its boundary) itself.
  const form = typeof FormData !== "undefined" && options.body instanceof FormData;
  if (options.body !== undefined && !form) headers["Content-Type"] = "application/json";
  if (options.token) headers.Authorization = `Bearer ${options.token}`;
  if (options.tenantId) headers["X-Tenant-Id"] = options.tenantId;
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/v1${path}`, {
      method: options.method ?? "GET",
      headers,
      body: form
        ? (options.body as FormData)
        : options.body === undefined
          ? undefined
          : JSON.stringify(options.body),
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "Cannot reach the API. Is it running?");
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = data?.detail ?? `Request failed (${res.status})`;
    throw new ApiError(res.status, detail, data?.code);
  }
  return data as T;
}
