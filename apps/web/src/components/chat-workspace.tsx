"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpenCheck, CircleStop, Download, FileText, MessageSquarePlus, Pencil, SendHorizontal, Trash2 } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";

import { TableView } from "@/components/document-explorer";
import { SqlBlock } from "@/components/sql-block";
import type { UsedMemory } from "@/lib/memory";
import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { fetchModels } from "@/components/playground";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { type DocumentRow, getJson, MODALITY_LABEL, send, STRATEGIES, type Strategy } from "@/lib/knowledge";
import { describeError, readProblem } from "@/lib/models";
import {
  type Citation, citationLabel, type Conversation, type ConversationDetail, type CorrectiveTrace, describeCorrective,
  describePlan, describeVerification, type QueryPlan, type RoutingMode, segmentAnswer, type Turn, turnsFromMessages,
  type Verification,
} from "@/lib/rag";
import { parseSse } from "@/lib/sse";
import { pickModel } from "@/lib/preferences";
import { cn } from "@/lib/utils";

export function ChatWorkspace() {
  const params = useSearchParams();
  const qc = useQueryClient();
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  const chatModels = (models.data?.data ?? []).filter((m) => m.capabilities.chat);

  const [kbId, setKbId] = useState<string>(params.get("kb") ?? "");
  const [model, setModel] = useState("");
  const [strategy, setStrategy] = useState<Strategy | "">("");
  const [docFilter, setDocFilter] = useState("");
  const [routing, setRouting] = useState<RoutingMode>("auto");
  const [extraKbs, setExtraKbs] = useState<string[]>([]);
  const [corrective, setCorrective] = useState<"auto" | "off">("auto");
  const [verifyMode, setVerifyMode] = useState<"lexical" | "model" | "off">("lexical");
  const [webFallback, setWebFallback] = useState(false);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<{ turn: string; source: string } | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  const activeKb = kbId || kbs.data?.[0]?.id || "";
  const activeModel = model || pickModel(chatModels.map((m) => m.id));
  const kb = kbs.data?.find((k) => k.id === activeKb);

  const documents = useQuery({
    queryKey: ["documents", activeKb],
    queryFn: () => getJson<{ data: DocumentRow[] }>(`/api/knowledge-bases/${activeKb}/documents`).then((r) => r.data),
    enabled: Boolean(activeKb),
  });

  const conversations = useQuery({
    queryKey: ["conversations", activeKb],
    queryFn: () => getJson<{ data: Conversation[] }>(`/api/conversations?knowledge_base_id=${activeKb}`).then((r) => r.data),
    enabled: Boolean(activeKb),
  });

  useEffect(() => { endRef.current?.scrollIntoView?.({ block: "end" }); }, [turns]);

  async function openConversation(id: string) {
    abortRef.current?.abort();
    const detail = await getJson<ConversationDetail>(`/api/conversations/${id}`);
    setConversationId(id);
    setTurns(turnsFromMessages(detail.messages));
    setSelected(null);
  }

  // ?conversation=<id> (e.g. from the command palette) opens that conversation once
  const linked = params.get("conversation");
  useEffect(() => {
    if (linked) void Promise.resolve(linked).then(openConversation).catch(() => undefined);
  }, [linked]);

  // a prompt rendered in the Prompt Library ("Ask in chat") arrives as a one-time draft
  useEffect(() => {
    void Promise.resolve().then(() => {
      try {
        const draft = sessionStorage.getItem("ragz-chat-draft");
        if (draft) {
          sessionStorage.removeItem("ragz-chat-draft");
          setInput(draft);
        }
      } catch {
        /* storage unavailable */
      }
    });
  }, []);

  function newChat() {
    abortRef.current?.abort();
    setConversationId(null);
    setTurns([]);
    setSelected(null);
  }

  const renameConversation = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) => send(`/api/conversations/${id}`, "PATCH", { title }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["conversations", activeKb] }),
  });

  const removeConversation = useMutation({
    mutationFn: (id: string) => send(`/api/conversations/${id}`, "DELETE"),
    onSuccess: async (_r, id) => {
      if (id === conversationId) newChat();
      await qc.invalidateQueries({ queryKey: ["conversations", activeKb] });
    },
  });

  function update(key: string, patch: Partial<Turn> | ((t: Turn) => Partial<Turn>)) {
    setTurns((ts) => ts.map((t) => (t.key === key ? { ...t, ...(typeof patch === "function" ? patch(t) : patch) } : t)));
  }

  async function ask(e?: FormEvent) {
    e?.preventDefault();
    const question = input.trim();
    if (!question || busy || !activeKb || !activeModel) return;
    const key = crypto.randomUUID();
    setTurns((ts) => [...ts, { key, question, answer: "", status: "retrieving", sources: [], standaloneQuery: null, model: null, error: null }]);
    setInput("");
    setBusy(true);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const res = await fetch(`/api/knowledge-bases/${activeKb}/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: question, model: activeModel, conversation_id: conversationId,
          ...(strategy ? { strategy } : {}), ...(docFilter ? { filters: { document_ids: [docFilter] } } : {}),
          routing, ...(extraKbs.length ? { knowledge_base_ids: extraKbs } : {}),
          corrective, verify: verifyMode, ...(webFallback ? { web_fallback: true } : {}),
        }),
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        update(key, { status: "error", error: await readProblem(res) });
        return;
      }
      for await (const ev of parseSse(res.body)) {
        const data = JSON.parse(ev.data) as Record<string, unknown>;
        if (ev.event === "retrieval") {
          setConversationId(String(data.conversation_id));
          update(key, { sources: data.sources as Citation[], standaloneQuery: String(data.standalone_query), status: "streaming",
            plan: (data.plan as QueryPlan | undefined) ?? null, corrective: (data.corrective as CorrectiveTrace | undefined) ?? null });
        } else if (ev.event === "start") {
          update(key, { model: String(data.model) });
        } else if (ev.event === "delta") {
          update(key, (t) => ({ answer: t.answer + String(data.content ?? "") }));
        } else if (ev.event === "done") {
          const cited = new Set(((data.citations as Citation[] | undefined) ?? []).map((c) => c.source));
          update(key, (t) => ({ status: data.status as Turn["status"], sources: t.sources.map((s) => ({ ...s, cited: cited.has(s.source) })),
            verification: (data.verification as Verification | null | undefined) ?? null, usedWeb: Boolean(data.used_web),
            memories: (data.memories_used as UsedMemory[] | undefined) ?? [] }));
        } else if (ev.event === "error") {
          update(key, { status: "error", error: describeError(String(data.code ?? "provider_error")) });
        }
      }
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === "AbortError";
      update(key, (t) => ({ status: aborted ? "cancelled" : "error", error: aborted ? null : "The connection was interrupted." , answer: t.answer }));
    } finally {
      setBusy(false);
      abortRef.current = null;
      await qc.invalidateQueries({ queryKey: ["conversations", activeKb] });
    }
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void ask();
    }
  }

  const noKbs = kbs.isSuccess && kbs.data.length === 0;

  return (
    <div className="grid gap-6 lg:grid-cols-[16rem_1fr]">
      <Card className="h-fit space-y-3">
        <label className="block text-xs font-medium text-muted">
          Knowledge base
          <select className={cn(fieldClass, "mt-1")} value={activeKb} disabled={busy}
            onChange={(e) => { setKbId(e.target.value); setDocFilter(""); setExtraKbs([]); newChat(); }}>
            {(kbs.data ?? []).map((k) => <option key={k.id} value={k.id}>{k.name}</option>)}
          </select>
        </label>
        <label className="block text-xs font-medium text-muted">
          Model
          <select className={cn(fieldClass, "mt-1")} value={activeModel} disabled={busy} onChange={(e) => setModel(e.target.value)}>
            {chatModels.length === 0 && <option value="">{models.isPending ? "Loading models…" : "No chat models"}</option>}
            {chatModels.map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
          </select>
        </label>
        <details className="text-xs text-muted">
          <summary className="cursor-pointer">Retrieval</summary>
          <label className="mt-2 block">Strategy
            <select className={cn(fieldClass, "mt-1")} value={strategy} disabled={busy} onChange={(e) => setStrategy(e.target.value as Strategy | "")}>
              <option value="">Knowledge-base default</option>
              {STRATEGIES.map((x) => <option key={x.value} value={x.value} disabled={x.value === "hybrid_rerank" && !kb?.rerank_model}>{x.label}</option>)}
            </select>
          </label>
          <label className="mt-2 block">Query routing
            <select className={cn(fieldClass, "mt-1")} value={routing} disabled={busy} onChange={(e) => setRouting(e.target.value as RoutingMode)}>
              <option value="auto">Automatic (split multi-part questions)</option>
              <option value="expand">Expanded (also search rephrasings)</option>
              <option value="off">Off (search the question as asked)</option>
            </select>
          </label>
          {(kbs.data ?? []).length > 1 && (
            <fieldset className="mt-2">
              <legend>Also search</legend>
              {(kbs.data ?? []).filter((k) => k.id !== activeKb).map((k) => (
                <label key={k.id} className="mt-1 flex items-center gap-2">
                  <input type="checkbox" checked={extraKbs.includes(k.id)} disabled={busy || (!extraKbs.includes(k.id) && extraKbs.length >= 4)}
                    onChange={(e) => setExtraKbs((xs) => e.target.checked ? [...xs, k.id] : xs.filter((x) => x !== k.id))} />
                  {k.name}
                </label>
              ))}
            </fieldset>
          )}
          <label className="mt-2 block">Answer checks
            <select className={cn(fieldClass, "mt-1")} value={corrective} disabled={busy} onChange={(e) => setCorrective(e.target.value as "auto" | "off")}>
              <option value="auto">Corrective (grade passages, retry when evidence is missing)</option>
              <option value="off">Off (use what the first search finds)</option>
            </select>
          </label>
          <label className="mt-2 block">Verify answers
            <select className={cn(fieldClass, "mt-1")} value={verifyMode} disabled={busy} onChange={(e) => setVerifyMode(e.target.value as "lexical" | "model" | "off")}>
              <option value="lexical">Check wording against sources</option>
              <option value="model">Also ask the model about unclear statements</option>
              <option value="off">Off</option>
            </select>
          </label>
          <label className="mt-2 flex items-center gap-2">
            <input type="checkbox" checked={webFallback} disabled={busy} onChange={(e) => setWebFallback(e.target.checked)} />
            Search the web when documents have no answer
          </label>
          <label className="mt-2 block">Only in document
            <select className={cn(fieldClass, "mt-1")} value={docFilter} disabled={busy} onChange={(e) => setDocFilter(e.target.value)}>
              <option value="">All documents</option>
              {(documents.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
            </select>
          </label>
        </details>
        <Button variant="outline" size="sm" className="w-full" onClick={newChat} disabled={busy}>
          <MessageSquarePlus aria-hidden="true" className="h-4 w-4" /> New chat
        </Button>
        <nav aria-label="Conversations">
          <ul className="space-y-1">
            {(conversations.data ?? []).map((c) => (
              <li key={c.id} className="group flex items-center gap-1">
                <button type="button" onClick={() => void openConversation(c.id)} disabled={busy}
                  aria-current={c.id === conversationId ? "true" : undefined}
                  className={cn("min-w-0 flex-1 truncate rounded-lg px-2 py-1.5 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                    c.id === conversationId ? "bg-glass-strong text-fg" : "text-muted hover:bg-glass-strong hover:text-fg")}>
                  {c.title}
                </button>
                <Button variant="ghost" size="icon" className="h-7 w-7 shrink-0" aria-label={`Rename conversation ${c.title}`}
                  disabled={renameConversation.isPending}
                  onClick={() => {
                    const title = window.prompt("Rename conversation", c.title)?.trim();
                    if (title && title !== c.title) renameConversation.mutate({ id: c.id, title });
                  }}>
                  <Pencil aria-hidden="true" className="h-3.5 w-3.5" />
                </Button>
                <a href={`/api/conversations/${c.id}/export`} download aria-label={`Export conversation ${c.title}`}
                  className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-muted hover:bg-glass-strong hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50">
                  <Download aria-hidden="true" className="h-3.5 w-3.5" />
                </a>
                <Button variant="ghost" size="icon" className="h-7 w-7 shrink-0" aria-label={`Delete conversation ${c.title}`}
                  disabled={removeConversation.isPending}
                  onClick={() => { if (window.confirm(`Delete "${c.title}"?`)) removeConversation.mutate(c.id); }}>
                  <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
                </Button>
              </li>
            ))}
          </ul>
        </nav>
      </Card>

      <div className="flex min-h-[60vh] flex-col gap-4">
        {kbs.isError && <p role="alert" className="text-sm text-bad">{kbs.error.message}</p>}
        {noKbs && (
          <Card>
            <CardTitle>No knowledge base yet</CardTitle>
            <CardDescription>Create a knowledge base and upload documents first. <Link className="text-accent underline" href="/knowledge">Go to Knowledge Bases</Link></CardDescription>
          </Card>
        )}
        {turns.length === 0 && !noKbs && (
          <Card>
            <CardTitle>Ask {kb ? `“${kb.name}”` : "your documents"}</CardTitle>
            <CardDescription>Answers use only the documents in this knowledge base and cite them like [S1]. If the documents don&apos;t cover a question, you&apos;ll be told instead of getting a guess.</CardDescription>
          </Card>
        )}

        <ol className="flex-1 space-y-5" aria-label="Conversation" aria-live="polite">
          {turns.map((t) => (
            <li key={t.key} className="space-y-2">
              <p className="ml-auto w-fit max-w-[85%] whitespace-pre-wrap rounded-2xl bg-accent/15 px-4 py-2 text-sm">{t.question}</p>
              <TurnAnswer turn={t} kbId={activeKb} selected={selected?.turn === t.key ? selected.source : null}
                onSelect={(source) => setSelected(source ? { turn: t.key, source } : null)} />
            </li>
          ))}
        </ol>
        <div ref={endRef} />

        <form onSubmit={ask} className="glass sticky bottom-4 flex items-end gap-2 rounded-2xl p-2" aria-label="Ask a question">
          <textarea aria-label="Question" rows={2} maxLength={8000} value={input} onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown} placeholder={activeKb ? "Ask a question about your documents…" : "Create a knowledge base first"}
            className={cn(fieldClass, "min-h-[2.75rem] resize-none border-0 bg-transparent")} disabled={!activeKb || noKbs} />
          {busy ? (
            <Button variant="outline" size="icon" aria-label="Stop generating" onClick={() => abortRef.current?.abort()}>
              <CircleStop aria-hidden="true" className="h-4 w-4" />
            </Button>
          ) : (
            <Button type="submit" size="icon" aria-label="Send question" disabled={!input.trim() || !activeKb || !activeModel}>
              <SendHorizontal aria-hidden="true" className="h-4 w-4" />
            </Button>
          )}
        </form>
      </div>
    </div>
  );
}

function TurnAnswer({ turn, kbId, selected, onSelect }: {
  turn: Turn; kbId: string; selected: string | null; onSelect: (source: string | null) => void;
}) {
  const byId = new Map(turn.sources.map((s) => [s.source, s]));
  const ordered = [...turn.sources].sort((a, b) => Number(b.cited) - Number(a.cited));
  const open = selected ? byId.get(selected) : undefined;
  const insufficient = turn.status === "insufficient_evidence";

  return (
    <div className={cn("glass max-w-[95%] rounded-2xl px-4 py-3 text-sm", insufficient && "border-warn/40")}>
      {turn.status === "retrieving" && <p className="text-muted">Searching the knowledge base…</p>}
      {insufficient && <p className="mb-1 flex items-center gap-1 text-xs font-medium text-warn"><BookOpenCheck aria-hidden="true" className="h-3.5 w-3.5" /> Not enough evidence</p>}
      <p className="whitespace-pre-wrap break-words leading-relaxed">
        {segmentAnswer(turn.answer).map((seg, i) => seg.kind === "text" ? <span key={i}>{seg.text}</span> : byId.has(seg.id) ? (
          <button key={i} type="button" onClick={() => onSelect(selected === seg.id ? null : seg.id)}
            aria-label={`Source ${seg.id}: ${citationLabel(byId.get(seg.id)!)}`} aria-expanded={selected === seg.id}
            className="mx-0.5 rounded-md bg-accent/15 px-1 align-baseline text-xs font-semibold text-accent hover:bg-accent/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50">
            {seg.id}
          </button>
        ) : <span key={i} className="text-xs text-muted">[{seg.id}]</span>)}
        {turn.status === "streaming" && <span aria-hidden="true" className="ml-0.5 animate-pulse">▍</span>}
      </p>
      {turn.error && <p role="alert" className="mt-2 text-xs text-bad">{turn.error}</p>}
      {turn.status === "cancelled" && turn.answer === "" && !turn.error && <p className="text-xs text-muted">Stopped.</p>}

      {open && <SourceCard source={open} kbId={kbId} />}

      {ordered.length > 0 && !insufficient && (
        <details className="mt-3 text-xs" open={false}>
          <summary className="cursor-pointer text-muted">
            {ordered.filter((s) => s.cited).length || "No"} cited · {ordered.length} retrieved source{ordered.length === 1 ? "" : "s"}
            {turn.model && <> · {turn.model}</>}
          </summary>
          <ul className="mt-2 space-y-2">
            {ordered.map((s) => <li key={s.source}><SourceCard source={s} kbId={kbId} /></li>)}
          </ul>
        </details>
      )}
      {turn.standaloneQuery && turn.standaloneQuery !== turn.question && (
        <p className="mt-2 text-[11px] text-muted">Searched for: “{turn.standaloneQuery}”</p>
      )}
      {turn.memories && turn.memories.length > 0 && (
        <details className="mt-2 text-[11px] text-muted">
          <summary>Used {turn.memories.length} {turn.memories.length === 1 ? "memory" : "memories"} about you (<Link className="text-accent underline" href="/memory">manage</Link>)</summary>
          <ul className="mt-1 list-disc pl-5" aria-label="Memories used">{turn.memories.map((m) => <li key={m.id}>{m.content}</li>)}</ul>
        </details>
      )}
      {turn.usedWeb && (
        <p className="mt-2 rounded-lg bg-warn/10 px-2 py-1 text-[11px] text-warn">This answer uses web search results, not your documents.</p>
      )}
      {describeVerification(turn.verification) && (
        <div className={cn("mt-2 text-[11px]", turn.verification?.unsupported.length ? "text-warn" : "text-muted")}>
          <p>{describeVerification(turn.verification)}</p>
          {turn.verification?.unsupported.length ? (
            <ul className="mt-1 list-disc pl-5" aria-label="Unsupported statements">
              {turn.verification.unsupported.map((c, i) => <li key={i}>{c.sentence} <span className="text-muted">({c.verdict})</span></li>)}
            </ul>
          ) : null}
        </div>
      )}
      {describeCorrective(turn.corrective) && <p className="mt-2 text-[11px] text-muted">Checks: {describeCorrective(turn.corrective)}</p>}
      {turn.plan && turn.plan.intent !== "chitchat" && turn.plan.source !== "off" && (
        <details className="mt-2 text-[11px] text-muted">
          <summary className="cursor-pointer">Plan: {describePlan(turn.plan)}</summary>
          <p className="mt-1">{turn.plan.reason}</p>
          {turn.plan.queries.length > 1 && (
            <ol className="mt-1 list-decimal pl-5" aria-label="Searches run">
              {turn.plan.queries.map((q, i) => <li key={i}>{q}</li>)}
            </ol>
          )}
        </details>
      )}
    </div>
  );
}

function SourceCard({ source, kbId }: { source: Citation; kbId: string }) {
  return (
    <div className="mt-2 rounded-xl border border-glass-border p-2 text-xs">
      <p className="mb-1 flex flex-wrap items-center gap-1 text-muted">
        <Badge tone={source.cited ? "accent" : "neutral"}>{source.source}</Badge>
        <FileText aria-hidden="true" className="h-3 w-3" />
        <span className="truncate">{citationLabel(source)}</span>
        <span className="ml-auto">{source.score.toFixed(2)}</span>
      </p>
      {source.modality && source.modality !== "text" && (
        <p className="mb-1"><Badge tone={source.modality === "image_description" ? "warn" : "neutral"}>
          {MODALITY_LABEL[source.modality]}{source.described_by ? ` by ${source.described_by}` : ""}
        </Badge></p>
      )}
      {source.asset_id && source.document_id && (
        <Image src={`/api/documents/${source.document_id}/assets/${source.asset_id}`} alt={`Image behind ${source.source}`}
          width={320} height={200} unoptimized className="mb-1 max-h-40 w-auto rounded border border-glass-border object-contain" />
      )}
      {source.modality === "table" || source.kind === "data"
        ? <TableView text={source.excerpt} />
        : <p className="line-clamp-5 whitespace-pre-wrap">{source.excerpt}</p>}
      {source.kind === "data" && source.sql && <SqlBlock sql={source.sql} label={`SQL behind ${source.source}`} />}
      {source.grade && <p className="mt-1 text-[11px] text-muted">{source.grade}</p>}
      {source.graph_facts && source.graph_facts.length > 0 && (
        <ul className="mt-1 space-y-0.5 text-[11px] text-muted" aria-label={`Graph facts in ${source.source}`}>
          {source.graph_facts.map((f) => <li key={f}>{f}</li>)}
        </ul>
      )}
      {source.kind === "topic" ? (
        <ul className="mt-1 space-y-0.5" aria-label={`Passages behind ${source.source}`}>
          {(source.evidence ?? []).map((e) => (
            <li key={e.chunk_id}>
              <Link className="text-accent underline" href={`/knowledge/${source.knowledge_base_id ?? kbId}?doc=${e.document_id}`}>
                {e.title} · passage {e.chunk_index + 1}
              </Link>
            </li>
          ))}
        </ul>
      ) : source.kind === "data" ? (
        <Link className="mt-1 inline-block text-accent underline" href={`/databases?kb=${source.knowledge_base_id ?? kbId}`}>
          Open in Database Explorer
        </Link>
      ) : source.kind === "web" && source.url ? (
        <a className="mt-1 inline-block break-all text-accent underline" href={source.url} target="_blank" rel="noopener noreferrer nofollow">
          {source.url}
        </a>
      ) : (
        <p className="mt-1 flex flex-wrap gap-x-3">
          <Link className="text-accent underline" href={`/knowledge/${source.knowledge_base_id ?? kbId}?doc=${source.document_id}`}>
            Open in Document Explorer
          </Link>
          {source.url && (
            <a className="break-all text-accent underline" href={source.url} target="_blank" rel="noopener noreferrer nofollow">
              Original source
            </a>
          )}
        </p>
      )}
    </div>
  );
}
