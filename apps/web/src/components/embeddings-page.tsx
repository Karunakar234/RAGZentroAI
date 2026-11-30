"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { fetchKnowledgeBases } from "@/components/knowledge-bases";
import { fetchModels } from "@/components/playground";
import { Badge } from "@/components/ui/badge";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";

/** Which embedding models exist and which knowledge bases use them (dimensions are fixed per knowledge base). */
export function EmbeddingsPage() {
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const embedders = (models.data?.data ?? []).filter((m) => m.capabilities.embeddings);
  const used = new Set((kbs.data ?? []).map((k) => k.embedding_model));
  const missing = [...used].filter((id) => models.isSuccess && !embedders.some((m) => m.id === id));

  return (
    <div className="space-y-4">
      <Card className="space-y-2">
        <CardTitle className="text-base">Embedding models</CardTitle>
        <CardDescription>
          Models that turn text into vectors for semantic search, from every connected provider. A knowledge base keeps
          the model and dimensions it was created with; to switch models, create a new knowledge base and re-upload.
        </CardDescription>
        {models.isError && <p role="alert" className="text-sm text-bad">{models.error.message}</p>}
        {models.isSuccess && embedders.length === 0 && (
          <p className="text-sm text-muted">No embedding model is available. Pull one in Ollama (e.g. <code>all-minilm</code>) or add a provider in <Link className="text-accent underline" href="/providers">Models &amp; Providers</Link>.</p>
        )}
        <ul className="divide-y divide-glass-border" aria-label="Embedding models">
          {embedders.map((m) => (
            <li key={m.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <code>{m.id}</code>
              {m.local ? <Badge tone="ok">local</Badge> : <Badge>cloud</Badge>}
              {used.has(m.id) && <Badge tone="accent">in use</Badge>}
            </li>
          ))}
        </ul>
        {missing.length > 0 && (
          <p role="status" className="text-xs text-warn">Used by a knowledge base but not reachable now: {missing.join(", ")}. Searches in those knowledge bases fail until the model is back.</p>
        )}
      </Card>
      <Card>
        <CardTitle className="text-sm">Knowledge bases</CardTitle>
        {kbs.isError && <p role="alert" className="mt-2 text-xs text-bad">{kbs.error.message}</p>}
        {kbs.data?.length === 0 && <p className="mt-2 text-xs text-muted">No knowledge bases yet.</p>}
        {(kbs.data?.length ?? 0) > 0 && (
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-muted"><tr><th className="py-1 pr-3 font-medium">Knowledge base</th><th className="pr-3 font-medium">Model</th>
                <th className="pr-3 font-medium">Dimensions</th><th className="pr-3 font-medium">Chunks</th><th className="font-medium">Chunk size / overlap</th></tr></thead>
              <tbody>
                {kbs.data!.map((k) => (
                  <tr key={k.id} className="border-t border-glass-border">
                    <td className="py-2 pr-3"><Link className="text-accent underline" href={`/knowledge/${k.id}`}>{k.name}</Link></td>
                    <td className="pr-3"><code className="text-xs">{k.embedding_model}</code></td>
                    <td className="pr-3">{k.embedding_dimensions}</td>
                    <td className="pr-3">{k.chunk_count.toLocaleString("en-US")}</td>
                    <td>{k.chunk_size} / {k.chunk_overlap}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
