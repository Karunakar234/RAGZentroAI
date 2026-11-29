"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, FileText, RefreshCw, Search, Trash2, Upload } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type ChangeEvent, type DragEvent, type FormEvent, use, useState } from "react";

import { fieldClass } from "@/components/knowledge-bases";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import {
  ACCEPTED_EXTENSIONS, checkFile, type ChunkRow, describeStatus, type DocumentDetail, type DocumentRow, formatBytes,
  getJson, isInFlight, type KnowledgeBase, MAX_UPLOAD_MB, type SearchHit, send, uploadFile,
} from "@/lib/knowledge";
import { cn } from "@/lib/utils";

interface UploadState {
  name: string;
  progress: number;
  message: string | null;
  failed: boolean;
}

function statusTone(doc: DocumentRow): "ok" | "bad" | "warn" | "neutral" {
  if (isInFlight(doc)) return "warn";
  if (doc.status === "indexed") return "ok";
  if (doc.status === "failed") return "bad";
  return "neutral";
}

export function DocumentExplorer({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const qc = useQueryClient();
  const router = useRouter();
  const kb = useQuery({ queryKey: ["knowledge-base", id], queryFn: () => getJson<KnowledgeBase>(`/api/knowledge-bases/${id}`) });
  const docs = useQuery({
    queryKey: ["documents", id],
    queryFn: () => getJson<{ data: DocumentRow[] }>(`/api/knowledge-bases/${id}/documents`).then((r) => r.data),
    // Poll while anything is being processed; stop when the queue for this KB is idle.
    refetchInterval: (q) => ((q.state.data ?? []).some(isInFlight) ? 1500 : false),
  });
  const [uploads, setUploads] = useState<UploadState[]>([]);
  const [selected, setSelected] = useState<string | null>(useSearchParams().get("doc"));  // ?doc= from a citation link
  const [dragging, setDragging] = useState(false);

  const refresh = () => Promise.all([
    qc.invalidateQueries({ queryKey: ["documents", id] }),
    qc.invalidateQueries({ queryKey: ["knowledge-base", id] }),
    qc.invalidateQueries({ queryKey: ["document"] }),
  ]);

  async function handleFiles(files: File[]) {
    for (const file of files) {
      const problem = checkFile(file);
      const entry: UploadState = { name: file.name, progress: 0, message: problem, failed: problem !== null };
      setUploads((u) => [entry, ...u.filter((x) => x.name !== file.name)].slice(0, 8));
      if (problem) continue;
      const update = (patch: Partial<UploadState>) =>
        setUploads((u) => u.map((x) => (x.name === file.name ? { ...x, ...patch } : x)));
      try {
        const result = await uploadFile(id, file, (progress) => update({ progress }));
        update({
          progress: 1,
          message: result.outcome === "duplicate" ? "Identical content is already in this knowledge base."
            : result.outcome === "new_version" ? `Uploaded as version ${result.document.version + 1}; the previous version stays searchable until it is indexed.`
              : "Uploaded; indexing has started.",
        });
      } catch (e) {
        update({ failed: true, message: (e as Error).message });
      }
      await refresh();
    }
  }

  const removeKb = useMutation({
    mutationFn: () => send(`/api/knowledge-bases/${id}`, "DELETE"),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["knowledge-bases"] });
      router.push("/knowledge");
    },
  });

  if (kb.isError) {
    return <Card><p role="alert" className="text-sm text-bad">{kb.error.message}</p><BackLink /></Card>;
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <BackLink />
          <h1 className="mt-2 text-2xl font-semibold tracking-tight">{kb.data?.name ?? "Knowledge base"}</h1>
          <Link href={`/chat?kb=${id}`} className="text-xs text-accent underline">Chat with this knowledge base</Link>
          {kb.data && (
            <p className="mt-1 flex flex-wrap gap-1 text-xs">
              <Badge tone="accent">{kb.data.embedding_model} · {kb.data.embedding_dimensions}d</Badge>
              <Badge>chunks of {kb.data.chunk_size} chars, {kb.data.chunk_overlap} overlap</Badge>
              <Badge>{kb.data.document_count} documents · {kb.data.chunk_count} chunks</Badge>
            </p>
          )}
        </div>
        <Button variant="outline" size="sm" disabled={removeKb.isPending}
          onClick={() => { if (window.confirm(`Delete "${kb.data?.name}" with all its documents and chunks?`)) removeKb.mutate(); }}>
          <Trash2 aria-hidden="true" className="h-4 w-4" /> Delete knowledge base
        </Button>
      </header>
      {removeKb.isError && <p role="alert" className="text-sm text-bad">{removeKb.error.message}</p>}

      <div className="grid gap-6 xl:grid-cols-[1fr_24rem]">
        <div className="space-y-6">
          <Card>
            <CardTitle>Upload documents</CardTitle>
            <CardDescription>PDF, DOCX, Markdown, HTML or text · up to {MAX_UPLOAD_MB} MB each. Uploading a file with the same name creates a new version.</CardDescription>
            <label
              onDragOver={(e: DragEvent) => { e.preventDefault(); setDragging(true); }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e: DragEvent) => { e.preventDefault(); setDragging(false); void handleFiles([...e.dataTransfer.files]); }}
              className={cn("mt-4 flex cursor-pointer flex-col items-center gap-2 rounded-xl border-2 border-dashed border-glass-border p-6 text-sm text-muted focus-within:ring-2 focus-within:ring-accent/50",
                dragging && "border-accent bg-accent/5")}>
              <Upload aria-hidden="true" className="h-5 w-5" />
              <span>Drop files here or <span className="text-accent underline">browse</span></span>
              <input type="file" multiple className="sr-only" aria-label="Choose files to upload" accept={ACCEPTED_EXTENSIONS.join(",")}
                onChange={(e: ChangeEvent<HTMLInputElement>) => { void handleFiles([...(e.target.files ?? [])]); e.target.value = ""; }} />
            </label>
            {uploads.length > 0 && (
              <ul className="mt-3 space-y-2" aria-label="Uploads">
                {uploads.map((u) => (
                  <li key={u.name} className="text-xs">
                    <div className="flex justify-between gap-2"><span className="truncate font-medium">{u.name}</span>
                      {!u.failed && u.progress < 1 && <span>{Math.round(u.progress * 100)}%</span>}</div>
                    {!u.failed && u.progress < 1 && (
                      <progress className="h-1 w-full" max={1} value={u.progress} aria-label={`Uploading ${u.name}`} />
                    )}
                    {u.message && <p role={u.failed ? "alert" : "status"} className={u.failed ? "text-bad" : "text-muted"}>{u.message}</p>}
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card>
            <CardTitle>Documents</CardTitle>
            {docs.isError && <p role="alert" className="mt-3 text-sm text-bad">{docs.error.message}</p>}
            {docs.data?.length === 0 && <p className="mt-3 text-sm text-muted">No documents yet.</p>}
            <ul className="mt-3 divide-y divide-glass-border" aria-label="Documents">
              {(docs.data ?? []).map((d) => (
                <li key={d.id} className="flex flex-wrap items-center gap-3 py-3">
                  <FileText aria-hidden="true" className="h-4 w-4 shrink-0 text-muted" />
                  <button type="button" onClick={() => setSelected(d.id)} aria-pressed={selected === d.id}
                    className="min-w-0 flex-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 rounded-md">
                    <span className="block truncate text-sm font-medium">{d.title}</span>
                    <span className="block text-xs text-muted">v{d.version} · {formatBytes(d.size_bytes)} · {describeStatus(d)}</span>
                    {isInFlight(d) && d.job_status === "running" && (
                      <progress className="mt-1 h-1 w-full" max={100} value={d.job_progress ?? 0} aria-label={`Indexing ${d.title}`} />
                    )}
                  </button>
                  <Badge tone={statusTone(d)}>{isInFlight(d) ? d.job_status : d.status}</Badge>
                </li>
              ))}
            </ul>
          </Card>
        </div>

        <div className="space-y-6">
          {selected && <DocumentPanel docId={selected} onDeleted={async () => { setSelected(null); await refresh(); }} onChanged={refresh} />}
          <SearchPreview kbId={id} />
        </div>
      </div>
    </div>
  );
}

function BackLink() {
  return (
    <Link href="/knowledge" className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg">
      <ArrowLeft aria-hidden="true" className="h-3 w-3" /> Knowledge bases
    </Link>
  );
}

function DocumentPanel({ docId, onDeleted, onChanged }: { docId: string; onDeleted: () => Promise<void>; onChanged: () => Promise<unknown> }) {
  const doc = useQuery({
    queryKey: ["document", docId],
    queryFn: () => getJson<DocumentDetail>(`/api/documents/${docId}`),
    refetchInterval: (q) => (q.state.data && isInFlight(q.state.data) ? 1500 : false),
  });
  const chunks = useQuery({
    queryKey: ["chunks", docId, doc.data?.indexed_at],
    queryFn: () => getJson<{ data: ChunkRow[] }>(`/api/documents/${docId}/chunks?limit=50`).then((r) => r.data),
    enabled: doc.data?.status === "indexed",
  });
  const reindex = useMutation({ mutationFn: () => send(`/api/documents/${docId}/reindex`, "POST"), onSuccess: onChanged });
  const remove = useMutation({ mutationFn: () => send(`/api/documents/${docId}`, "DELETE"), onSuccess: onDeleted });
  const d = doc.data;

  return (
    <Card aria-label="Document details">
      {doc.isError && <p role="alert" className="text-sm text-bad">{doc.error.message}</p>}
      {d && (
        <>
          <CardTitle className="truncate">{d.title}</CardTitle>
          <CardDescription>{describeStatus(d)}</CardDescription>
          <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
            <dt className="text-muted">Version</dt><dd>{d.version} of {d.versions.length}</dd>
            <dt className="text-muted">Size</dt><dd>{formatBytes(d.size_bytes)}</dd>
            <dt className="text-muted">Type</dt><dd className="truncate">{d.mime_type}</dd>
            <dt className="text-muted">Indexed</dt><dd>{d.indexed_at ? new Date(d.indexed_at).toLocaleString() : "—"}</dd>
          </dl>
          <div className="mt-3 flex gap-2">
            <Button size="sm" variant="outline" disabled={reindex.isPending || isInFlight(d)} onClick={() => reindex.mutate()}>
              <RefreshCw aria-hidden="true" className="h-4 w-4" /> Re-index
            </Button>
            <Button size="sm" variant="outline" disabled={remove.isPending}
              onClick={() => { if (window.confirm(`Delete "${d.title}", its chunks and stored file?`)) remove.mutate(); }}>
              <Trash2 aria-hidden="true" className="h-4 w-4" /> Delete
            </Button>
          </div>
          {(reindex.error ?? remove.error) && <p role="alert" className="mt-2 text-xs text-bad">{(reindex.error ?? remove.error)?.message}</p>}
          <h3 className="mt-4 text-xs font-semibold">Recent jobs</h3>
          <ul className="mt-1 space-y-1 text-xs text-muted">
            {d.jobs.map((j) => (
              <li key={j.id}>v{j.document_version} · {j.status} · attempt {j.attempts}/{j.max_attempts}{j.error_message ? ` · ${j.error_message}` : ""}</li>
            ))}
          </ul>
          {chunks.data && (
            <>
              <h3 className="mt-4 text-xs font-semibold">Chunks ({d.chunk_count}{d.chunk_count > chunks.data.length ? `, first ${chunks.data.length} shown` : ""})</h3>
              <ol className="mt-1 max-h-96 space-y-2 overflow-y-auto pr-1" tabIndex={0} aria-label="Chunks">
                {chunks.data.map((c) => (
                  <li key={c.chunk_index} className="rounded-lg border border-glass-border p-2 text-xs">
                    <p className="mb-1 text-muted">
                      #{c.chunk_index}{c.page_number ? ` · page ${c.page_number}` : ""}
                      {c.metadata.headings?.length ? ` · ${c.metadata.headings.join(" › ")}` : ""}
                    </p>
                    <p className="whitespace-pre-wrap break-words">{c.content}</p>
                  </li>
                ))}
              </ol>
            </>
          )}
        </>
      )}
    </Card>
  );
}

function SearchPreview({ kbId }: { kbId: string }) {
  const [query, setQuery] = useState("");
  const search = useMutation({
    mutationFn: async () => (await (await send(`/api/knowledge-bases/${kbId}/search`, "POST", { query, k: 5 })).json()) as { data: SearchHit[] },
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (query.trim()) search.mutate();
  }

  return (
    <Card>
      <CardTitle>Search preview</CardTitle>
      <CardDescription>Semantic search over the indexed chunks. Answers with citations arrive in v0.4.</CardDescription>
      <form onSubmit={submit} className="mt-3 flex gap-2" role="search" aria-label="Search this knowledge base">
        <input aria-label="Search query" className={fieldClass} value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Ask about your documents" />
        <Button type="submit" size="icon" aria-label="Search" disabled={search.isPending}><Search aria-hidden="true" className="h-4 w-4" /></Button>
      </form>
      {search.isError && <p role="alert" className="mt-2 text-xs text-bad">{search.error.message}</p>}
      {search.data && (
        <ol className="mt-3 space-y-2" aria-label="Search results">
          {search.data.data.length === 0 && <li className="text-xs text-muted">No indexed chunks yet.</li>}
          {search.data.data.map((h) => (
            <li key={h.id} className="rounded-lg border border-glass-border p-2 text-xs">
              <p className="mb-1 flex justify-between gap-2 text-muted">
                <span className="truncate">{h.title}{h.page_number ? ` · p.${h.page_number}` : ""}</span>
                <span>{h.score.toFixed(3)}</span>
              </p>
              <p className="line-clamp-4 whitespace-pre-wrap">{h.content}</p>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}
