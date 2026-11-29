"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, FileText, RefreshCw, Search, Trash2, Upload } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type ChangeEvent, type DragEvent, type FormEvent, use, useState } from "react";

import { fieldClass } from "@/components/knowledge-bases";
import { fetchModels } from "@/components/playground";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import {
  ACCEPTED_EXTENSIONS, type AssetRow, checkFile, type ChunkRow, cleanFilters, describeMedia, describeStatus, type DocumentDetail,
  type DocumentRow, MODALITY_LABEL, parseTable,
  formatBytes, getJson, isInFlight, type KnowledgeBase, matchSummary, MAX_UPLOAD_MB, SEARCH_LANGUAGES, type SearchLanguage,
  type SearchResult, send, STRATEGIES, type Strategy, uploadFile,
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
          {kb.data && <RetrievalSettings key={kb.data.updated_at} kb={kb.data} onSaved={refresh} />}
          <SearchPreview kbId={id} kb={kb.data} documents={docs.data ?? []} />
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
  const assets = useQuery({
    queryKey: ["assets", docId, doc.data?.indexed_at],
    queryFn: () => getJson<{ data: AssetRow[] }>(`/api/documents/${docId}/assets`).then((r) => r.data),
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
          {describeMedia(d.media) && <p className="mt-1 text-xs text-muted" aria-label="Media">{describeMedia(d.media)}</p>}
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
          {assets.data && assets.data.length > 0 && (
            <>
              <h3 className="mt-4 text-xs font-semibold">Images ({assets.data.length})</h3>
              <ul className="mt-1 grid grid-cols-3 gap-2" aria-label="Images">
                {assets.data.map((a) => (
                  <li key={a.id}>
                    <a href={`/api/documents/${docId}/assets/${a.id}`} target="_blank" rel="noopener noreferrer"
                      className="block rounded-lg border border-glass-border p-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50">
                      <Image src={`/api/documents/${docId}/assets/${a.id}`} alt={a.kind === "page" ? `Scanned page ${a.page_number}` : `Image${a.page_number ? ` on page ${a.page_number}` : ""}`}
                        width={a.width} height={a.height} unoptimized className="h-20 w-full object-contain" />
                    </a>
                  </li>
                ))}
              </ul>
            </>
          )}
          {chunks.data && (
            <>
              <h3 className="mt-4 text-xs font-semibold">Chunks ({d.chunk_count}{d.chunk_count > chunks.data.length ? `, first ${chunks.data.length} shown` : ""})</h3>
              <ol className="mt-1 max-h-96 space-y-2 overflow-y-auto pr-1" tabIndex={0} aria-label="Chunks">
                {chunks.data.map((c) => (
                  <li key={c.chunk_index} className="rounded-lg border border-glass-border p-2 text-xs">
                    <p className="mb-1 flex flex-wrap items-center gap-1 text-muted">
                      #{c.chunk_index}{c.page_number ? ` · page ${c.page_number}` : ""}
                      {c.metadata.headings?.length ? ` · ${c.metadata.headings.join(" › ")}` : ""}
                      {c.metadata.kind && c.metadata.kind !== "text" && (
                        <Badge tone={c.metadata.kind === "image_description" ? "warn" : "neutral"}>
                          {MODALITY_LABEL[c.metadata.kind]}
                          {c.metadata.kind === "ocr" && c.metadata.ocr_confidence ? ` · ${Math.round(c.metadata.ocr_confidence)}% confidence` : ""}
                          {c.metadata.described_by ? ` · ${c.metadata.described_by}` : ""}
                        </Badge>
                      )}
                    </p>
                    {c.metadata.kind === "table" ? <TableView text={c.content} /> : <p className="whitespace-pre-wrap break-words">{c.content}</p>}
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

/** A chunk of a table (rendered as "| a | b |" rows by the engine) shown as an HTML table. */
export function TableView({ text }: { text: string }) {
  const rows = parseTable(text);
  if (rows.length < 2) return <p className="whitespace-pre-wrap break-words">{text}</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs">
        <thead><tr>{rows[0].map((h, i) => <th key={i} scope="col" className="border-b border-glass-border px-1 py-0.5 font-semibold">{h}</th>)}</tr></thead>
        <tbody>{rows.slice(1).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className="px-1 py-0.5">{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

function SearchPreview({ kbId, kb, documents }: { kbId: string; kb?: KnowledgeBase; documents: DocumentRow[] }) {
  const [query, setQuery] = useState("");
  const [strategy, setStrategy] = useState<Strategy | "">("");
  const [docFilter, setDocFilter] = useState("");
  const [heading, setHeading] = useState("");
  const search = useMutation({
    mutationFn: async () => (await (await send(`/api/knowledge-bases/${kbId}/search`, "POST", {
      query, k: 5, ...(strategy ? { strategy } : {}),
      filters: cleanFilters({ document_ids: docFilter ? [docFilter] : [], heading }),
    })).json()) as SearchResult,
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (query.trim()) search.mutate();
  }

  const defaultLabel = STRATEGIES.find((x) => x.value === kb?.retrieval_strategy)?.label ?? "default";
  return (
    <Card>
      <CardTitle>Search preview</CardTitle>
      <CardDescription>Try the retrieval the chat uses. Results show why each passage matched.</CardDescription>
      <form onSubmit={submit} className="mt-3 space-y-2" role="search" aria-label="Search this knowledge base">
        <div className="flex gap-2">
          <input aria-label="Search query" className={fieldClass} value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Ask about your documents" />
          <Button type="submit" size="icon" aria-label="Search" disabled={search.isPending}><Search aria-hidden="true" className="h-4 w-4" /></Button>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <label className="text-xs text-muted">Strategy
            <select aria-label="Search strategy" className={cn(fieldClass, "mt-1")} value={strategy} onChange={(e) => setStrategy(e.target.value as Strategy | "")}>
              <option value="">Knowledge-base default ({defaultLabel})</option>
              {STRATEGIES.map((x) => <option key={x.value} value={x.value} disabled={x.value === "hybrid_rerank" && !kb?.rerank_model}>{x.label}</option>)}
            </select>
          </label>
          <label className="text-xs text-muted">Only in document
            <select aria-label="Search only in document" className={cn(fieldClass, "mt-1")} value={docFilter} onChange={(e) => setDocFilter(e.target.value)}>
              <option value="">All documents</option>
              {documents.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
            </select>
          </label>
        </div>
        <input aria-label="Only under heading containing" className={fieldClass} value={heading} onChange={(e) => setHeading(e.target.value)} placeholder="Only under a heading containing… (optional)" />
      </form>
      {search.isError && <p role="alert" className="mt-2 text-xs text-bad">{search.error.message}</p>}
      {search.data && (
        <>
          <p className="mt-3 text-[11px] text-muted">
            {STRATEGIES.find((x) => x.value === search.data.strategy)?.label} · {Object.entries(search.data.timings_ms).map(([k, v]) => `${k} ${v} ms`).join(" · ")}
            {search.data.rerank_error && <span className="text-warn"> · reranking skipped ({search.data.rerank_error})</span>}
          </p>
          <ol className="mt-2 space-y-2" aria-label="Search results">
            {search.data.data.length === 0 && <li className="text-xs text-muted">No matching passages.</li>}
            {search.data.data.map((h) => (
              <li key={h.id} className="rounded-lg border border-glass-border p-2 text-xs">
                <p className="mb-1 flex justify-between gap-2 text-muted">
                  <span className="truncate">{h.title}{h.page_number ? ` · p.${h.page_number}` : ""}</span>
                  <span>{h.score.toFixed(3)}</span>
                </p>
                <p className="line-clamp-4 whitespace-pre-wrap">{h.content}</p>
                <p className="mt-1 text-[11px] text-muted">{matchSummary(h)}</p>
              </li>
            ))}
          </ol>
        </>
      )}
    </Card>
  );
}

function RetrievalSettings({ kb, onSaved }: { kb: KnowledgeBase; onSaved: () => Promise<unknown> }) {
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  const chatModels = (models.data?.data ?? []).filter((m) => m.capabilities.chat);
  const embedModels = (models.data?.data ?? []).filter((m) => m.capabilities.embeddings);
  const visionModels = (models.data?.data ?? []).filter((m) => m.capabilities.chat && m.capabilities.vision);
  const [form, setForm] = useState({
    retrieval_strategy: kb.retrieval_strategy, vector_weight: String(kb.vector_weight), keyword_weight: String(kb.keyword_weight),
    rerank_model: kb.rerank_model ?? "", rerank_method: kb.rerank_method, text_search_config: kb.text_search_config,
    embedding_model: kb.embedding_model, graph_model: kb.graph_model ?? "",
    ocr: kb.ocr ?? "auto", vision_model: kb.vision_model ?? "",
  });
  const [message, setMessage] = useState<string | null>(null);
  const reindexes = form.embedding_model !== kb.embedding_model || form.text_search_config !== kb.text_search_config
    || (form.graph_model !== (kb.graph_model ?? "") && form.graph_model !== "")
    || form.ocr !== (kb.ocr ?? "auto") || form.vision_model !== (kb.vision_model ?? "");
  const save = useMutation({
    mutationFn: async () => {
      const body: Record<string, unknown> = {
        retrieval_strategy: form.retrieval_strategy, vector_weight: Number(form.vector_weight), keyword_weight: Number(form.keyword_weight),
        rerank_model: form.rerank_model || null, rerank_method: form.rerank_method,
      };
      if (form.text_search_config !== kb.text_search_config) body.text_search_config = form.text_search_config;
      if (form.embedding_model !== kb.embedding_model) body.embedding_model = form.embedding_model;
      if (form.graph_model !== (kb.graph_model ?? "")) body.graph_model = form.graph_model || null;
      if (form.ocr !== (kb.ocr ?? "auto")) body.ocr = form.ocr;
      if (form.vision_model !== (kb.vision_model ?? "")) body.vision_model = form.vision_model || null;
      return (await (await send(`/api/knowledge-bases/${kb.id}`, "PATCH", body)).json()) as { documents_requeued: number };
    },
    onSuccess: async (r) => {
      setMessage(r.documents_requeued ? `Saved. Re-indexing ${r.documents_requeued} document${r.documents_requeued === 1 ? "" : "s"}.` : "Saved.");
      await onSaved();
    },
    onError: (e: Error) => setMessage(e.message),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (reindexes && !window.confirm("Changing the embedding model, language, knowledge-graph model, OCR or image descriptions re-indexes every document in this knowledge base. Continue?")) return;
    save.mutate();
  }

  return (
    <details className="glass rounded-2xl p-5 text-sm">
      <summary className="cursor-pointer font-semibold">Retrieval settings</summary>
      <form onSubmit={submit} className="mt-3 space-y-3" aria-label="Retrieval settings">
        <label className="block text-xs text-muted">Default strategy
          <select className={cn(fieldClass, "mt-1")} value={form.retrieval_strategy} onChange={(e) => setForm({ ...form, retrieval_strategy: e.target.value as Strategy })}>
            {STRATEGIES.map((x) => <option key={x.value} value={x.value} disabled={x.value === "graph" && !form.graph_model}>{x.label}: {x.hint}</option>)}
          </select>
        </label>
        <label className="block text-xs text-muted">Knowledge graph
          <select className={cn(fieldClass, "mt-1")} value={form.graph_model} aria-label="Knowledge graph model" aria-describedby="graph-model-hint"
            onChange={(e) => setForm({ ...form, graph_model: e.target.value,
              retrieval_strategy: !e.target.value && form.retrieval_strategy === "graph" ? "hybrid" : form.retrieval_strategy })}>
            <option value="">Off</option>
            {form.graph_model && !chatModels.some((m) => m.id === form.graph_model) && <option value={form.graph_model}>{form.graph_model}</option>}
            {chatModels.map((m) => <option key={m.id} value={m.id}>Extract with {m.id}</option>)}
          </select>
          <span id="graph-model-hint" className="mt-1 block">One model call per passage while indexing. Turning it on processes every document again; turning it off removes the graph.</span>
        </label>
        <div className="grid grid-cols-2 gap-2">
          <label className="block text-xs text-muted">OCR
            <select className={cn(fieldClass, "mt-1")} value={form.ocr} aria-label="OCR for scans and images"
              onChange={(e) => setForm({ ...form, ocr: e.target.value as "off" | "auto" })}>
              <option value="auto">Read scanned pages and images</option>
              <option value="off">Off</option>
            </select>
          </label>
          <label className="block text-xs text-muted">Image descriptions
            <select className={cn(fieldClass, "mt-1")} value={form.vision_model} aria-label="Vision model for image descriptions"
              onChange={(e) => setForm({ ...form, vision_model: e.target.value })}>
              <option value="">Off</option>
              {form.vision_model && !visionModels.some((m) => m.id === form.vision_model) && <option value={form.vision_model}>{form.vision_model}</option>}
              {visionModels.map((m) => <option key={m.id} value={m.id}>Describe with {m.id}</option>)}
            </select>
          </label>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <label className="block text-xs text-muted">Semantic weight
            <input type="number" min={0} max={10} step={0.1} required className={cn(fieldClass, "mt-1")} value={form.vector_weight} onChange={(e) => setForm({ ...form, vector_weight: e.target.value })} />
          </label>
          <label className="block text-xs text-muted">Keyword weight
            <input type="number" min={0} max={10} step={0.1} required className={cn(fieldClass, "mt-1")} value={form.keyword_weight} onChange={(e) => setForm({ ...form, keyword_weight: e.target.value })} />
          </label>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <label className="block text-xs text-muted">Reranker
            <select className={cn(fieldClass, "mt-1")} value={form.rerank_model} onChange={(e) => setForm({ ...form, rerank_model: e.target.value })}>
              <option value="">None</option>
              {form.rerank_model && !chatModels.some((m) => m.id === form.rerank_model) && <option value={form.rerank_model}>{form.rerank_model}</option>}
              {chatModels.map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
            </select>
          </label>
          <label className="block text-xs text-muted">Rerank method
            <select className={cn(fieldClass, "mt-1")} value={form.rerank_method} onChange={(e) => setForm({ ...form, rerank_method: e.target.value as "llm" | "api" })}>
              <option value="llm">Chat model as judge</option>
              <option value="api">Cross-encoder /rerank API</option>
            </select>
          </label>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <label className="block text-xs text-muted">Keyword language
            <select className={cn(fieldClass, "mt-1")} value={form.text_search_config} onChange={(e) => setForm({ ...form, text_search_config: e.target.value as SearchLanguage })}>
              {SEARCH_LANGUAGES.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
          </label>
          <label className="block text-xs text-muted">Embedding model
            <select className={cn(fieldClass, "mt-1")} value={form.embedding_model} onChange={(e) => setForm({ ...form, embedding_model: e.target.value })}>
              {!embedModels.some((m) => m.id === kb.embedding_model) && <option value={kb.embedding_model}>{kb.embedding_model}</option>}
              {embedModels.map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
            </select>
          </label>
        </div>
        {reindexes && <p className="text-xs text-warn">Saving re-indexes every document; until each finishes, it is missing from semantic search.</p>}
        {message && <p role="status" className="text-xs text-muted">{message}</p>}
        <Button type="submit" size="sm" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save settings"}</Button>
      </form>
    </details>
  );
}
