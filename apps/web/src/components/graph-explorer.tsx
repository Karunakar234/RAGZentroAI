"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Network, RefreshCw, Search } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useDeferredValue, useState } from "react";

import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import {
  type BuildResult, type Community, describeGraph, type EntityDetail, type EntityRow, type GraphStats, radialLayout,
  relationFrom,
} from "@/lib/graph";
import { getJson, send } from "@/lib/knowledge";
import { cn } from "@/lib/utils";

export function GraphExplorer() {
  const params = useSearchParams();
  const qc = useQueryClient();
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const [kbId, setKbId] = useState(params.get("kb") ?? "");
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const [selected, setSelected] = useState<string | null>(null);
  const [buildMessage, setBuildMessage] = useState<string | null>(null);

  const activeKb = kbId || kbs.data?.[0]?.id || "";
  const stats = useQuery({
    queryKey: ["graph", activeKb],
    queryFn: () => getJson<GraphStats>(`/api/knowledge-bases/${activeKb}/graph`),
    enabled: Boolean(activeKb),
  });
  const entities = useQuery({
    queryKey: ["graph-entities", activeKb, q],
    queryFn: () => getJson<{ data: EntityRow[] }>(
      `/api/knowledge-bases/${activeKb}/graph/entities?limit=100${q ? `&q=${encodeURIComponent(q)}` : ""}`).then((r) => r.data),
    enabled: Boolean(activeKb),
  });
  const detail = useQuery({
    queryKey: ["graph-entity", activeKb, selected],
    queryFn: () => getJson<EntityDetail>(`/api/knowledge-bases/${activeKb}/graph/entities/${selected}`),
    enabled: Boolean(activeKb && selected),
  });
  const communities = useQuery({
    queryKey: ["graph-communities", activeKb],
    queryFn: () => getJson<{ data: Community[] }>(`/api/knowledge-bases/${activeKb}/graph/communities`).then((r) => r.data),
    enabled: Boolean(activeKb),
  });
  const build = useMutation({
    mutationFn: async () => (await (await send(`/api/knowledge-bases/${activeKb}/graph/communities`, "POST", {})).json()) as BuildResult,
    onSuccess: async (r) => {
      const extra = [r.failed ? `${r.failed} could not be summarized` : "", r.skipped ? `${r.skipped} had no passages` : ""]
        .filter(Boolean).join(", ");
      setBuildMessage(`Built ${r.built} topic summar${r.built === 1 ? "y" : "ies"}${extra ? ` (${extra})` : ""}.`);
      await qc.invalidateQueries({ queryKey: ["graph-communities", activeKb] });
      await qc.invalidateQueries({ queryKey: ["graph", activeKb] });
    },
    onError: (e: Error) => setBuildMessage(e.message),
  });

  const graphOff = stats.isSuccess && !stats.data.graph_model;
  const noKbs = kbs.isSuccess && kbs.data.length === 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-3">
        <label className="block text-xs font-medium text-muted">
          Knowledge base
          <select className={cn(fieldClass, "mt-1 min-w-56")} value={activeKb}
            onChange={(e) => { setKbId(e.target.value); setSelected(null); setBuildMessage(null); }}>
            {(kbs.data ?? []).map((k) => <option key={k.id} value={k.id}>{k.name}</option>)}
          </select>
        </label>
        {stats.data && <p className="text-sm text-muted" role="status">{describeGraph(stats.data)}</p>}
      </div>
      {kbs.isError && <p role="alert" className="text-sm text-bad">{kbs.error.message}</p>}
      {stats.isError && <p role="alert" className="text-sm text-bad">{stats.error.message}</p>}
      {noKbs && (
        <Card>
          <CardTitle>No knowledge base yet</CardTitle>
          <CardDescription>Create one first. <Link className="text-accent underline" href="/knowledge">Go to Knowledge Bases</Link></CardDescription>
        </Card>
      )}
      {graphOff && (
        <Card>
          <CardTitle>The knowledge graph is off</CardTitle>
          <CardDescription>
            Choose a graph model in the knowledge base&apos;s retrieval settings. While indexing, it extracts the people,
            teams, projects and other entities each passage names and the facts linking them.{" "}
            <Link className="text-accent underline" href={`/knowledge/${activeKb}`}>Open retrieval settings</Link>
          </CardDescription>
        </Card>
      )}

      {!graphOff && activeKb && (
        <div className="grid gap-6 lg:grid-cols-[18rem_1fr]">
          <Card className="h-fit space-y-3">
            <label className="flex items-center gap-2 text-xs text-muted">
              <Search aria-hidden="true" className="h-3.5 w-3.5" />
              <input className={fieldClass} aria-label="Find an entity" placeholder="Find an entity" value={search}
                maxLength={200} onChange={(e) => setSearch(e.target.value)} />
            </label>
            <nav aria-label="Entities">
              {entities.data?.length === 0 && <p className="text-xs text-muted">No entities{q ? " match" : " yet"}.</p>}
              <ul className="max-h-[28rem] space-y-1 overflow-auto">
                {(entities.data ?? []).map((e) => (
                  <li key={e.id}>
                    <button type="button" onClick={() => setSelected(e.id)} aria-current={e.id === selected ? "true" : undefined}
                      className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                        e.id === selected ? "bg-glass-strong text-fg" : "text-muted hover:bg-glass-strong hover:text-fg")}>
                      <span className="min-w-0 flex-1 truncate">{e.name}</span>
                      <span className="text-[11px]">{e.type} · {e.degree}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </nav>
          </Card>

          <div className="space-y-4">
            {!selected && (
              <Card>
                <CardTitle className="text-base">Pick an entity</CardTitle>
                <CardDescription>See what it is connected to, and the passages that state each fact.</CardDescription>
              </Card>
            )}
            {detail.isError && <p role="alert" className="text-sm text-bad">{detail.error.message}</p>}
            {detail.data && <EntityPanel detail={detail.data} kbId={activeKb} onSelect={setSelected} />}

            <Card className="space-y-3" role="region" aria-label="Topic summaries">
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle className="text-base">Topic summaries</CardTitle>
                <Button size="sm" variant="outline" className="ml-auto" disabled={build.isPending} onClick={() => build.mutate()}>
                  <RefreshCw aria-hidden="true" className={cn("h-3.5 w-3.5", build.isPending && "animate-spin")} />
                  {build.isPending ? "Building…" : communities.data?.length ? "Rebuild" : "Build"}
                </Button>
              </div>
              <CardDescription>
                Groups of related entities, each summarized from the passages behind it. Chat uses them for questions about the
                whole collection (&ldquo;what are the main themes?&rdquo;). They are cleared whenever documents change.
              </CardDescription>
              {buildMessage && <p role="status" className="text-xs text-muted">{buildMessage}</p>}
              {communities.data?.length === 0 && <p className="text-xs text-muted">None yet.</p>}
              <ul className="space-y-2">
                {(communities.data ?? []).map((c) => (
                  <li key={c.id} className="rounded-xl border border-glass-border p-3 text-sm">
                    <p className="font-medium">{c.title}</p>
                    <p className="mt-1 text-muted">{c.summary}</p>
                    <p className="mt-1 text-[11px] text-muted">{c.size} entities · from {c.chunk_ids.length} passage{c.chunk_ids.length === 1 ? "" : "s"} · {c.model}</p>
                  </li>
                ))}
              </ul>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}

function EntityPanel({ detail, kbId, onSelect }: { detail: EntityDetail; kbId: string; onSelect: (id: string) => void }) {
  const placed = radialLayout(detail, 120);
  return (
    <Card className="space-y-4" role="region" aria-label={`Entity ${detail.name}`}>
      <div className="flex items-center gap-2">
        <Network aria-hidden="true" className="h-4 w-4 text-accent" />
        <CardTitle className="text-base">{detail.name}</CardTitle>
        <Badge>{detail.type}</Badge>
      </div>
      {placed.length > 0 && (
        <svg viewBox="-200 -160 400 320" className="h-64 w-full text-muted" role="img"
          aria-label={`${detail.name} and ${placed.length} connected entit${placed.length === 1 ? "y" : "ies"}`}>
          {placed.map((p) => (
            <g key={p.id}>
              <line x1={0} y1={0} x2={p.x} y2={p.y} stroke="currentColor" strokeOpacity={0.4} />
              <text x={p.x / 2} y={p.y / 2 - 4} fontSize={9} textAnchor="middle" fill="currentColor">{p.label}</text>
            </g>
          ))}
          <circle r={7} className="fill-accent" />
          <text y={-12} fontSize={11} textAnchor="middle" className="fill-fg">{detail.name}</text>
          {placed.map((p) => (
            <g key={`n-${p.id}`} className="cursor-pointer" onClick={() => onSelect(p.id)}>
              <circle cx={p.x} cy={p.y} r={5} fill="currentColor" />
              <text x={p.x} y={p.y + 16} fontSize={10} textAnchor="middle" className="fill-fg">{p.name}</text>
            </g>
          ))}
        </svg>
      )}
      <section aria-label="Relations">
        <h3 className="text-sm font-semibold">Relations</h3>
        {detail.relations.length === 0 && <p className="text-xs text-muted">No relations.</p>}
        <ul className="mt-1 space-y-1 text-sm">
          {detail.relations.map((r) => {
            const v = relationFrom(detail.id, r);
            return (
              <li key={r.id} className="flex flex-wrap items-baseline gap-1">
                {v.outgoing ? <span>{detail.name}</span> : (
                  <button type="button" className="text-accent underline" onClick={() => onSelect(v.otherId)}>{v.otherName}</button>)}
                {" "}<span className="text-muted">{v.verb}</span>{" "}
                {v.outgoing ? (
                  <button type="button" className="text-accent underline" onClick={() => onSelect(v.otherId)}>{v.otherName}</button>
                ) : <span>{detail.name}</span>}{" "}
                {(r.evidence ?? []).slice(0, 3).map((ev, i) => (
                  <Link key={ev.chunk_id} className="text-[11px] text-muted underline" href={`/knowledge/${kbId}?doc=${ev.document_id}`}
                    title={ev.description ?? undefined}>source {i + 1}</Link>
                ))}
              </li>
            );
          })}
        </ul>
      </section>
      <section aria-label="Mentions">
        <h3 className="text-sm font-semibold">Mentioned in</h3>
        <ul className="mt-1 space-y-2">
          {detail.mentions.map((m) => (
            <li key={m.chunk_id} className="rounded-xl border border-glass-border p-2 text-xs">
              <Link className="text-accent underline" href={`/knowledge/${kbId}?doc=${m.document_id}`}>
                {m.title} · passage {m.chunk_index + 1}{m.page_number ? ` · page ${m.page_number}` : ""}
              </Link>
              <p className="mt-1 line-clamp-3 whitespace-pre-wrap text-muted">{m.excerpt}</p>
            </li>
          ))}
        </ul>
      </section>
    </Card>
  );
}
