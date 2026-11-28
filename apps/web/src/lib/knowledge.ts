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
  job_stage: "extracting" | "chunking" | "embedding" | "storing" | null;
  job_progress: number | null;
  job_attempts: number | null;
  job_max_attempts: number | null;
}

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
  metadata: { headings?: string[] };
  token_count: number | null;
  document_version: number;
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
}

export const ACCEPTED_EXTENSIONS = [".pdf", ".docx", ".md", ".markdown", ".html", ".htm", ".txt"];
export const MAX_UPLOAD_MB = 50;

/** Client-side pre-check (the server re-validates by content). Returns an error message or null. */
export function checkFile(file: { name: string; size: number }): string | null {
  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!ACCEPTED_EXTENSIONS.includes(ext)) return `${file.name}: unsupported type (use PDF, DOCX, Markdown, HTML or text).`;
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
  storing: "Saving",
};

/** One human-readable line describing where a document is in the pipeline. */
export function describeStatus(doc: Pick<DocumentRow, "status" | "job_status" | "job_stage" | "job_progress"
  | "job_attempts" | "job_max_attempts" | "error_message" | "chunk_count">): string {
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
    return `Indexed · ${doc.chunk_count} chunk${doc.chunk_count === 1 ? "" : "s"}${note}`;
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

export async function send(url: string, method: "POST" | "DELETE", body?: unknown): Promise<Response> {
  const res = await fetch(url, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw new Error(await readProblem(res));
  return res;
}
