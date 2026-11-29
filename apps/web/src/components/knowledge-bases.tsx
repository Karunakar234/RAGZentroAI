"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LibraryBig } from "lucide-react";
import Link from "next/link";
import { type FormEvent, useState } from "react";

import { fetchModels } from "@/components/playground";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { getJson, type KnowledgeBase, SEARCH_LANGUAGES, send } from "@/lib/knowledge";
import { cn } from "@/lib/utils";

export const fieldClass =
  "w-full rounded-xl border border-glass-border bg-glass px-3 py-2 text-sm text-fg placeholder:text-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50";

export function fetchKnowledgeBases(): Promise<KnowledgeBase[]> {
  return getJson<{ data: KnowledgeBase[] }>("/api/knowledge-bases").then((r) => r.data);
}

/** Knowledge base list with a create form. `compact` hides the form (used by the Document Explorer entry page). */
export function KnowledgeBases({ compact = false }: { compact?: boolean }) {
  const qc = useQueryClient();
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000, enabled: !compact });
  const embeddingModels = (models.data?.data ?? []).filter((m) => m.capabilities.embeddings);
  const [form, setForm] = useState({ name: "", description: "", model: "", chunkSize: "1000", overlap: "150", language: "english" });
  const [error, setError] = useState<string | null>(null);

  const create = useMutation({
    mutationFn: () => send("/api/knowledge-bases", "POST", {
      name: form.name.trim(),
      description: form.description.trim() || null,
      embedding_model: form.model || embeddingModels[0]?.id,
      chunk_size: Number(form.chunkSize),
      chunk_overlap: Number(form.overlap),
      text_search_config: form.language,
    }),
    onSuccess: async () => {
      setForm((f) => ({ ...f, name: "", description: "" }));
      setError(null);
      await qc.invalidateQueries({ queryKey: ["knowledge-bases"] });
    },
    onError: (e: Error) => setError(e.message),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (Number(form.overlap) >= Number(form.chunkSize) / 2) {
      setError("Overlap must be less than half of the chunk size.");
      return;
    }
    create.mutate();
  }

  const list = (
    <Card>
      <CardTitle>{compact ? "Choose a knowledge base" : "Knowledge bases"}</CardTitle>
      <CardDescription>Each knowledge base uses one embedding model; its vector size is fixed when it is created.</CardDescription>
      {kbs.isError && <p role="alert" className="mt-4 text-sm text-bad">{kbs.error.message}</p>}
      {kbs.isPending && <p className="mt-4 text-sm text-muted">Loading…</p>}
      {kbs.data?.length === 0 && (
        <p className="mt-4 text-sm text-muted">No knowledge bases yet.{compact ? " Create one under Knowledge Bases." : " Create one to start uploading documents."}</p>
      )}
      <ul className="mt-4 grid gap-3 sm:grid-cols-2" aria-label="Knowledge bases">
        {(kbs.data ?? []).map((kb) => (
          <li key={kb.id}>
            <Link href={`/knowledge/${kb.id}`}
              className="block rounded-xl border border-glass-border p-4 transition-colors hover:bg-glass-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50">
              <p className="flex items-center gap-2 font-medium">
                <LibraryBig aria-hidden="true" className="h-4 w-4 text-accent" />
                {kb.name}
              </p>
              {kb.description && <p className="mt-1 line-clamp-2 text-xs text-muted">{kb.description}</p>}
              <p className="mt-2 flex flex-wrap gap-1 text-xs">
                <Badge>{kb.document_count} document{kb.document_count === 1 ? "" : "s"}</Badge>
                <Badge>{kb.chunk_count} chunks</Badge>
                <Badge tone="accent">{kb.embedding_model} · {kb.embedding_dimensions}d</Badge>
              </p>
            </Link>
          </li>
        ))}
      </ul>
    </Card>
  );

  if (compact) return list;

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
      {list}
      <Card className="h-fit">
        <CardTitle>New knowledge base</CardTitle>
        <CardDescription>Documents are split into overlapping chunks and embedded with the chosen model.</CardDescription>
        <form onSubmit={submit} className="mt-4 space-y-3" aria-label="Create knowledge base">
          <label className="block text-xs font-medium text-muted">
            Name
            <input required maxLength={200} className={cn(fieldClass, "mt-1")} value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Product docs" />
          </label>
          <label className="block text-xs font-medium text-muted">
            Description (optional)
            <input maxLength={2000} className={cn(fieldClass, "mt-1")} value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </label>
          <label className="block text-xs font-medium text-muted">
            Embedding model
            <select required className={cn(fieldClass, "mt-1")} value={form.model || embeddingModels[0]?.id || ""}
              onChange={(e) => setForm({ ...form, model: e.target.value })}>
              {embeddingModels.length === 0 && <option value="">{models.isPending ? "Loading models…" : "No embedding models found"}</option>}
              {embeddingModels.map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
            </select>
          </label>
          {models.isSuccess && embeddingModels.length === 0 && (
            <p className="text-xs text-warn">Pull an embedding model first, for example <code>ollama pull nomic-embed-text</code>, or add a provider that offers embeddings.</p>
          )}
          <div className="grid grid-cols-2 gap-2">
            <label className="block text-xs font-medium text-muted">
              Chunk size (chars)
              <input type="number" min={200} max={8000} required className={cn(fieldClass, "mt-1")} value={form.chunkSize}
                onChange={(e) => setForm({ ...form, chunkSize: e.target.value })} />
            </label>
            <label className="block text-xs font-medium text-muted">
              Overlap (chars)
              <input type="number" min={0} max={3999} required className={cn(fieldClass, "mt-1")} value={form.overlap}
                onChange={(e) => setForm({ ...form, overlap: e.target.value })} />
            </label>
          </div>
          <label className="block text-xs font-medium text-muted">
            Keyword search language
            <select className={cn(fieldClass, "mt-1")} value={form.language} onChange={(e) => setForm({ ...form, language: e.target.value })}>
              {SEARCH_LANGUAGES.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
          </label>
          {error && <p role="alert" className="text-xs text-bad">{error}</p>}
          <Button type="submit" className="w-full" disabled={create.isPending || embeddingModels.length === 0}>
            {create.isPending ? "Creating…" : "Create knowledge base"}
          </Button>
        </form>
      </Card>
    </div>
  );
}
