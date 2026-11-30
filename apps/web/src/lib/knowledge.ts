/** Types mirroring the gateway's knowledge API, plus helpers shared by the knowledge UI. */

import { readProblem } from "@/lib/models";

export interface KnowledgeBase {
  id: string;
  name: string;
  description: string | null;
  embedding_model: string;
  embedding_dimensions: number;
  chunk_size: number;
  chunk_overlap: number;
  text_search_config: SearchLanguage;
  retrieval_strategy: Strategy;
  vector_weight: number;
  keyword_weight: number;
  rerank_model: string | null;
  rerank_method: "llm" | "api";
  /** v0.9: chat model that extracts entities and relations while indexing; null = no knowledge graph. */
  graph_model: string | null;
  /** v0.10: OCR for scanned pages and images ("auto"), and a vision model that describes images. */
  ocr?: "off" | "auto";
  vision_model?: string | null;
  document_count: number;
  chunk_count: number;
  created_at: string;
  updated_at: string;
}

export type DocumentStatus = "pending" | "processing" | "indexed" | "failed";
export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface DocumentRow {
  id: string;
  knowledge_base_id: string;
  title: string;
  mime_type: string;
  version: number;
  status: DocumentStatus;
  size_bytes: number | null;
  chunk_count: number;
  indexed_at: string | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  job_id: string | null;
  job_status: JobStatus | null;
  job_stage: "extracting" | "chunking" | "embedding" | "graph" | "storing" | null;
  job_progress: number | null;
  job_attempts: number | null;
  job_max_attempts: number | null;
  graph_status?: "off" | "extracted" | "partial" | "failed";
  graph_chunks_failed?: number;
  media?: MediaSummary;
}

/** What the media stage did for a document (v0.10). */
export interface MediaSummary {
  ocr_pages?: number;
  images?: number;
  ocr_images?: number;
  described?: number;
  skipped_images?: number;
  tables?: number;
  errors?: number;
  ocr_unavailable?: boolean;
}

export type Modality = "text" | "ocr" | "table" | "image_description";

export interface AssetRow {
  id: string;
  document_version: number;
  kind: "image" | "page";
  page_number: number | null;
  width: number;
  height: number;
  size_bytes: number;
}

/** "2 scanned pages read by OCR · 1 table · 3 images (1 described)" ("" when nothing happened). */
export function describeMedia(m: MediaSummary | undefined): string {
  if (!m) return "";
  const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const parts: string[] = [];
  if (m.ocr_pages) parts.push(`${plural(m.ocr_pages, "scanned page")} read by OCR`);
  if (m.tables) parts.push(plural(m.tables, "table"));
  if (m.images) {
    const extra = [m.ocr_images ? `${m.ocr_images} with text` : "", m.described ? `${m.described} described` : ""].filter(Boolean);
    parts.push(`${plural(m.images, "image")}${extra.length ? ` (${extra.join(", ")})` : ""}`);
  }
  if (m.skipped_images) parts.push(`${plural(m.skipped_images, "image")} skipped`);
  if (m.errors) parts.push(`${plural(m.errors, "problem")} while reading images`);
  if (m.ocr_unavailable) parts.push("OCR is not installed on the server");
  return parts.join(" · ");
}

/** Rows of a table chunk rendered as "| a | b |" lines (the separator line is skipped). */
export function parseTable(text: string): string[][] {
  return text.split("\n")
    .filter((line) => line.startsWith("|") && line.endsWith("|"))
    .map((line) => line.slice(1, -1).split("|").map((c) => c.trim()))
    .filter((cells) => !cells.every((c) => /^-+$/.test(c)));
}

export const MODALITY_LABEL: Record<Modality, string> = {
  text: "Text",
  ocr: "OCR text",
  table: "Table",
  image_description: "Generated image description",
};

export interface DocumentDetail extends DocumentRow {
  versions: { version: number; content_sha256: string; size_bytes: number; mime_type: string; created_at: string }[];
  jobs: {
    id: string;
    document_version: number;
    status: JobStatus;
    stage: string | null;
    progress: number;
    attempts: number;
    max_attempts: number;
    error_code: string | null;
    error_message: string | null;
    created_at: string;
    started_at: string | null;
    finished_at: string | null;
  }[];
}

export interface ChunkRow {
  chunk_index: number;
  content: string;
  page_number: number | null;
  metadata: {
    headings?: string[];
    kind?: Modality;
    asset_id?: string;
    ocr_confidence?: number;
    described_by?: string;
    table?: { columns: string[]; first_row: number; rows: number };
  };
  token_count: number | null;
  document_version: number;
}

export type Strategy = "vector" | "keyword" | "hybrid" | "hybrid_rerank" | "graph";
export type SearchLanguage = "simple" | "english" | "spanish" | "french" | "german" | "italian" | "portuguese" | "dutch" | "russian";

export const STRATEGIES: { value: Strategy; label: string; hint: string }[] = [
  { value: "hybrid", label: "Hybrid", hint: "keyword + semantic, fused by rank" },
  { value: "vector", label: "Semantic", hint: "embedding similarity only" },
  { value: "keyword", label: "Keyword", hint: "full-text match with stemming" },
  { value: "hybrid_rerank", label: "Hybrid + rerank", hint: "hybrid, then a reranker reorders the top results" },
  { value: "graph", label: "Graph + hybrid", hint: "hybrid plus passages linked through the knowledge graph" },
];
export const SEARCH_LANGUAGES: SearchLanguage[] = ["english", "simple", "spanish", "french", "german", "italian", "portuguese", "dutch", "russian"];

export interface SearchFilters {
  document_ids?: string[];
  mime_types?: string[];
  heading?: string;
  created_after?: string;
  created_before?: string;
}

export interface SearchHit {
  id: string;
  chunk_index: number;
  content: string;
  page_number: number | null;
  metadata: { headings?: string[] };
  document_id: string;
  title: string;
  score: number;
  vector_score: number | null;
  keyword_score: number | null;
  keyword_coverage: number | null;
  vector_rank: number | null;
  keyword_rank: number | null;
  rerank_score?: number | null;
}

export interface SearchResult {
  query: string;
  strategy: Strategy;
  timings_ms: Record<string, number>;
  rerank_error: string | null;
  data: SearchHit[];
}

/** Why a hit matched, in a few words (for the search preview). */
export function matchSummary(h: SearchHit): string {
  const parts: string[] = [];
  if (h.vector_rank) parts.push(`semantic #${h.vector_rank} (${(h.vector_score ?? 0).toFixed(2)})`);
  if (h.keyword_rank) parts.push(`keyword #${h.keyword_rank} (${Math.round((h.keyword_coverage ?? 0) * 100)}% of terms)`);
  if (h.rerank_score != null) parts.push(`rerank ${h.rerank_score.toFixed(2)}`);
  return parts.join(" · ");
}

export function cleanFilters(f: SearchFilters): SearchFilters {
  const out: SearchFilters = {};
  if (f.document_ids?.length) out.document_ids = f.document_ids;
  if (f.mime_types?.length) out.mime_types = f.mime_types;
  if (f.heading?.trim()) out.heading = f.heading.trim();
  if (f.created_after) out.created_after = f.created_after;
  if (f.created_before) out.created_before = f.created_before;
  return out;
}

export const ACCEPTED_EXTENSIONS = [".pdf", ".docx", ".md", ".markdown", ".html", ".htm", ".txt", ".png", ".jpg", ".jpeg"];
export const MAX_UPLOAD_MB = 50;

/** Client-side pre-check (the server re-validates by content). Returns an error message or null. */
export function checkFile(file: { name: string; size: number }): string | null {
  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!ACCEPTED_EXTENSIONS.includes(ext)) return `${file.name}: unsupported type (use PDF, DOCX, Markdown, HTML, text, PNG or JPEG).`;
  if (file.size === 0) return `${file.name}: the file is empty.`;
  if (file.size > MAX_UPLOAD_MB * 1_048_576) return `${file.name}: larger than ${MAX_UPLOAD_MB} MB.`;
  return null;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1_048_576) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1_048_576).toFixed(1)} MB`;
}

const STAGE_TEXT: Record<string, string> = {
  extracting: "Extracting text",
  chunking: "Chunking",
  embedding: "Embedding",
  graph: "Extracting entities and relations",
  storing: "Saving",
};

/** One human-readable line describing where a document is in the pipeline. */
/** Knowledge-graph extraction outcome for an indexed document ("" when the graph is off). */
export function graphNote(doc: Pick<DocumentRow, "graph_status" | "graph_chunks_failed">): string {
  switch (doc.graph_status) {
    case "extracted": return " · graph extracted";
    case "partial": return ` · graph partial (${doc.graph_chunks_failed ?? 0} passage${doc.graph_chunks_failed === 1 ? "" : "s"} not extracted)`;
    case "failed": return " · graph extraction failed";
    default: return "";
  }
}

export function describeStatus(doc: Pick<DocumentRow, "status" | "job_status" | "job_stage" | "job_progress"
  | "job_attempts" | "job_max_attempts" | "error_message" | "chunk_count" | "graph_status" | "graph_chunks_failed">): string {
  if (doc.job_status === "queued") {
    return (doc.job_attempts ?? 0) > 0
      ? `Retrying (attempt ${(doc.job_attempts ?? 0) + 1} of ${doc.job_max_attempts ?? 3})`
      : "Queued";
  }
  if (doc.job_status === "running") {
    return `${STAGE_TEXT[doc.job_stage ?? ""] ?? "Processing"} · ${doc.job_progress ?? 0}%`;
  }
  if (doc.status === "failed") return doc.error_message ?? "Processing failed";
  if (doc.status === "indexed") {
    const note = doc.job_status === "failed" ? " (latest version failed; previous version kept)" : "";
    return `Indexed · ${doc.chunk_count} chunk${doc.chunk_count === 1 ? "" : "s"}${graphNote(doc)}${note}`;
  }
  return "Pending";
}

export function isInFlight(doc: Pick<DocumentRow, "job_status">): boolean {
  return doc.job_status === "queued" || doc.job_status === "running";
}

export interface UploadResult {
  outcome: "created" | "new_version" | "duplicate";
  document: DocumentRow;
}

/** Upload raw bytes with progress (fetch has no upload progress, so XMLHttpRequest is used). */
export function uploadFile(kbId: string, file: File, onProgress: (fraction: number) => void,
  signal?: AbortSignal): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/knowledge-bases/${kbId}/documents?filename=${encodeURIComponent(file.name)}`);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onerror = () => reject(new Error(`${file.name}: network error during upload.`));
    xhr.onabort = () => reject(new Error(`${file.name}: upload cancelled.`));
    xhr.onload = async () => {
      const response = new Response(xhr.responseText, {
        status: xhr.status, headers: { "Content-Type": xhr.getResponseHeader("Content-Type") ?? "application/json" },
      });
      if (xhr.status >= 200 && xhr.status < 300) resolve((await response.json()) as UploadResult);
      else reject(new Error(`${file.name}: ${await readProblem(response)}`));
    };
    signal?.addEventListener("abort", () => xhr.abort());
    xhr.send(file);
  });
}

export async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) throw new Error(await readProblem(res));
  return (await res.json()) as T;
}

export async function send(url: string, method: "POST" | "PATCH" | "PUT" | "DELETE", body?: unknown): Promise<Response> {
  const res = await fetch(url, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw new Error(await readProblem(res));
  return res;
}
