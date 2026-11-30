"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FlaskConical } from "lucide-react";
import Link from "next/link";
import { type FormEvent, useState } from "react";

import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { matchSummary, type SearchResult, send, type Strategy, STRATEGIES } from "@/lib/knowledge";
import { cn } from "@/lib/utils";
import { overlap } from "@/lib/workspace";

const DEFAULT_PICK: Strategy[] = ["vector", "keyword", "hybrid"];

/** Run one query through several retrieval strategies side by side, on real data. */
export function RagStudio() {
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const [kbId, setKbId] = useState("");
  const [query, setQuery] = useState("");
  const [k, setK] = useState(5);
  const [picked, setPicked] = useState<Strategy[]>(DEFAULT_PICK);
  const activeKb = kbId || kbs.data?.[0]?.id || "";
  const kb = kbs.data?.find((x) => x.id === activeKb);

  const run = useMutation({
    mutationFn: async () => Promise.all(picked.map(async (strategy) => {
      try {
        const res = await send(`/api/knowledge-bases/${activeKb}/search`, "POST", { query: query.trim(), k, strategy });
        return { strategy, result: (await res.json()) as SearchResult, error: null as string | null };
      } catch (e) {
        return { strategy, result: null, error: e instanceof Error ? e.message : "Search failed." };
      }
    })),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (query.trim() && activeKb && picked.length) run.mutate();
  }

  const results = run.data ?? [];
  const base = results.find((r) => r.result)?.result?.data ?? [];

  return (
    <div className="space-y-4">
      <Card className="space-y-3">
        <form onSubmit={submit} className="space-y-3" aria-label="Compare retrieval strategies">
          <div className="grid gap-3 sm:grid-cols-[1fr_8rem]">
            <label className="block text-xs font-medium text-muted">Knowledge base
              <select className={cn(fieldClass, "mt-1")} value={activeKb} onChange={(e) => setKbId(e.target.value)}>
                {(kbs.data ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
              </select>
            </label>
            <label className="block text-xs font-medium text-muted">Results each
              <input type="number" min={1} max={20} className={cn(fieldClass, "mt-1")} value={k} onChange={(e) => setK(Math.min(20, Math.max(1, Number(e.target.value) || 5)))} />
            </label>
          </div>
          <label className="block text-xs font-medium text-muted">Query
            <input className={cn(fieldClass, "mt-1")} maxLength={4000} value={query} onChange={(e) => setQuery(e.target.value)} placeholder="e.g. How long do refunds take?" />
          </label>
          <fieldset className="flex flex-wrap gap-3 text-sm">
            <legend className="mb-1 text-xs font-medium text-muted">Strategies</legend>
            {STRATEGIES.map((s) => (
              <label key={s.value} className="flex items-center gap-1" title={s.hint}>
                <input type="checkbox" checked={picked.includes(s.value)}
                  onChange={(e) => setPicked(e.target.checked ? [...picked, s.value] : picked.filter((x) => x !== s.value))} />
                {s.label}
              </label>
            ))}
          </fieldset>
          <Button type="submit" disabled={!query.trim() || !activeKb || picked.length === 0 || run.isPending}>
            <FlaskConical aria-hidden="true" className="h-4 w-4" /> {run.isPending ? "Comparing…" : "Compare"}
          </Button>
        </form>
        {kb && <CardDescription>The knowledge base&apos;s default is <strong>{STRATEGIES.find((s) => s.value === kb.retrieval_strategy)?.label}</strong>. Change it in <Link className="text-accent underline" href={`/knowledge/${kb.id}`}>its settings</Link>.</CardDescription>}
        {kbs.data?.length === 0 && <p className="text-sm text-muted">Create a knowledge base first.</p>}
      </Card>

      {results.length > 0 && (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {results.map(({ strategy, result, error }) => (
            <Card key={strategy} className="space-y-2" role="region" aria-label={`${STRATEGIES.find((s) => s.value === strategy)?.label} results`}>
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle className="text-sm">{STRATEGIES.find((s) => s.value === strategy)?.label}</CardTitle>
                {result && <Badge>{Math.round(Object.values(result.timings_ms).reduce((a, b) => a + b, 0))} ms</Badge>}
                {result && <Badge tone="accent">{Math.round(overlap(base, result.data) * 100)}% shared with the first</Badge>}
              </div>
              {error && <p role="alert" className="text-xs text-bad">{error}</p>}
              {result?.rerank_error && <p className="text-xs text-warn">Reranker unavailable: {result.rerank_error}</p>}
              {result?.data.length === 0 && <p className="text-xs text-muted">No passage matched.</p>}
              <ol className="space-y-2 text-xs">
                {result?.data.map((h, i) => (
                  <li key={h.id} className="rounded-lg bg-glass-strong p-2">
                    <p className="font-medium">{i + 1}. {h.title}{h.page_number ? `, p. ${h.page_number}` : ""} <span className="text-muted">({h.score.toFixed(3)})</span></p>
                    <p className="mt-1 line-clamp-3 text-muted">{h.content}</p>
                    <p className="mt-1 text-[11px] text-muted">{matchSummary(h)}</p>
                  </li>
                ))}
              </ol>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
