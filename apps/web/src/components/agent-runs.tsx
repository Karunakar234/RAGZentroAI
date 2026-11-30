"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, Check, CircleStop, Play, ShieldAlert, Trash2 } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type FormEvent, useEffect, useRef, useState } from "react";

import { TableView } from "@/components/document-explorer";
import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { SqlBlock } from "@/components/sql-block";
import { fetchModels } from "@/components/playground";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import {
  type AgentRunDetail, type AgentStep, applyEvent, BUDGET_LIMITS, type Budgets, budgetMeters, clampBudgets,
  DEFAULT_BUDGETS, describeStop, EMPTY_RUN, fromDetail, type LiveRun, type RunSummary, STATUS_TEXT, stepTitle,
} from "@/lib/agents";
import { getJson, send } from "@/lib/knowledge";
import { readProblem } from "@/lib/models";
import { citationLabel, describeVerification, segmentAnswer } from "@/lib/rag";
import { parseSse } from "@/lib/sse";
import { pickModel } from "@/lib/preferences";
import { cn } from "@/lib/utils";

const BUDGET_FIELDS: { key: keyof Budgets; label: string; step: number }[] = [
  { key: "max_steps", label: "Steps", step: 1 },
  { key: "max_model_calls", label: "Model calls", step: 1 },
  { key: "max_tokens", label: "Tokens", step: 1000 },
  { key: "max_seconds", label: "Seconds", step: 5 },
  { key: "max_cost_usd", label: "Cost (USD)", step: 0.01 },
];

export function AgentRuns() {
  const params = useSearchParams();
  const qc = useQueryClient();
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  const chatModels = (models.data?.data ?? []).filter((m) => m.capabilities.chat);

  const [kbId, setKbId] = useState(params.get("kb") ?? "");
  const [model, setModel] = useState("");
  const [question, setQuestion] = useState("");
  const [budgets, setBudgets] = useState<Budgets>(DEFAULT_BUDGETS);
  const [verifyMode, setVerifyMode] = useState<"lexical" | "model" | "off">("lexical");
  const [live, setLive] = useState<LiveRun>(EMPTY_RUN);
  const [busy, setBusy] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const activeKb = kbId || kbs.data?.[0]?.id || "";
  const activeModel = model || pickModel(chatModels.map((m) => m.id));
  const kb = kbs.data?.find((k) => k.id === activeKb);

  const history = useQuery({
    queryKey: ["agent-runs", activeKb],
    queryFn: () => getJson<{ data: RunSummary[] }>(`/api/agent-runs?knowledge_base_id=${activeKb}`).then((r) => r.data),
    enabled: Boolean(activeKb),
  });

  /** POST, then fold the streamed events into page state. */
  async function stream(url: string, body: unknown, initial: LiveRun) {
    setBusy(true);
    setLive(initial);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const res = await fetch(url, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        const error = await readProblem(res);
        setLive((s) => ({ ...s, error }));
        return;
      }
      for await (const ev of parseSse(res.body)) {
        const data = JSON.parse(ev.data) as Record<string, unknown>;
        setLive((s) => applyEvent(s, ev.event, data));
      }
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === "AbortError";
      setLive((s) => ({ ...s, error: aborted ? "Stopped." : "The connection was interrupted." }));
    } finally {
      setBusy(false);
      abortRef.current = null;
      await qc.invalidateQueries({ queryKey: ["agent-runs", activeKb] });
    }
  }

  function start(e: FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (!q || busy || !activeKb || !activeModel) return;
    void stream(`/api/knowledge-bases/${activeKb}/agent-runs`,
      { question: q, model: activeModel, budgets: clampBudgets(budgets), verify: verifyMode }, EMPTY_RUN);
  }

  function decide(approve: boolean) {
    if (!live.id || !live.approval || busy) return;
    void stream(`/api/agent-runs/${live.id}/approvals/${live.approval.id}`, { approve, stream: true },
      { ...live, approval: null, error: null });
  }

  async function open(id: string) {
    abortRef.current?.abort();
    const detail = await getJson<AgentRunDetail>(`/api/agent-runs/${id}`);
    setLive(fromDetail(detail));
    setQuestion(detail.question);
  }

  // ?run=<id> (e.g. from the command palette) opens that run once
  const linkedRun = params.get("run");
  useEffect(() => {
    if (linkedRun) void Promise.resolve(linkedRun).then(open).catch(() => undefined);
  }, [linkedRun]);

  const remove = useMutation({
    mutationFn: (id: string) => send(`/api/agent-runs/${id}`, "DELETE"),
    onSuccess: async (_r, id) => {
      if (id === live.id) setLive(EMPTY_RUN);
      await qc.invalidateQueries({ queryKey: ["agent-runs", activeKb] });
    },
  });

  const noKbs = kbs.isSuccess && kbs.data.length === 0;
  const run = live.run;
  const meters = run ? budgetMeters(run.budgets, run.usage) : null;

  return (
    <div className="grid gap-6 lg:grid-cols-[18rem_1fr]">
      <div className="space-y-4">
        <Card className="space-y-3">
          <form onSubmit={start} className="space-y-3" aria-label="Start an agent run">
            <label className="block text-xs font-medium text-muted">
              Knowledge base
              <select className={cn(fieldClass, "mt-1")} value={activeKb} disabled={busy}
                onChange={(e) => { setKbId(e.target.value); setLive(EMPTY_RUN); }}>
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
            <label className="block text-xs font-medium text-muted">
              Task
              <textarea aria-label="Task for the agent" rows={4} maxLength={8000} value={question} disabled={busy || noKbs}
                onChange={(e) => setQuestion(e.target.value)} className={cn(fieldClass, "mt-1 resize-y")}
                placeholder="e.g. Compare the refund and shipping policies" />
            </label>
            <details className="text-xs text-muted">
              <summary className="cursor-pointer">Budgets</summary>
              <div className="mt-2 grid grid-cols-2 gap-2">
                {BUDGET_FIELDS.map((f) => (
                  <label key={f.key} className="block">
                    {f.label}
                    <input type="number" className={cn(fieldClass, "mt-1")} aria-label={`Budget: ${f.label}`} disabled={busy}
                      min={BUDGET_LIMITS[f.key].min} max={BUDGET_LIMITS[f.key].max} step={f.step} value={budgets[f.key]}
                      onChange={(e) => setBudgets((b) => ({ ...b, [f.key]: Number(e.target.value) }))} />
                  </label>
                ))}
              </div>
              <p className="mt-2">The run stops when any limit is reached. Cost only applies to paid providers.</p>
              <label className="mt-2 block">Verify answers
                <select className={cn(fieldClass, "mt-1")} value={verifyMode} disabled={busy} onChange={(e) => setVerifyMode(e.target.value as "lexical" | "model" | "off")}>
                  <option value="lexical">Check wording against sources</option>
                  <option value="model">Also ask the model about unclear statements</option>
                  <option value="off">Off</option>
                </select>
              </label>
            </details>
            {busy ? (
              <Button type="button" variant="outline" className="w-full" onClick={() => abortRef.current?.abort()}>
                <CircleStop aria-hidden="true" className="h-4 w-4" /> Stop
              </Button>
            ) : (
              <Button type="submit" className="w-full" disabled={!question.trim() || !activeKb || !activeModel}>
                <Play aria-hidden="true" className="h-4 w-4" /> Run agent
              </Button>
            )}
          </form>
        </Card>
        <Card>
          <CardTitle className="text-sm">History</CardTitle>
          <nav aria-label="Agent run history" className="mt-2">
            {history.data?.length === 0 && <p className="text-xs text-muted">No runs yet.</p>}
            <ul className="space-y-1">
              {(history.data ?? []).map((r) => (
                <li key={r.id} className="flex items-center gap-1">
                  <button type="button" onClick={() => void open(r.id)} disabled={busy}
                    aria-current={r.id === live.id ? "true" : undefined}
                    className={cn("min-w-0 flex-1 rounded-lg px-2 py-1.5 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                      r.id === live.id ? "bg-glass-strong text-fg" : "text-muted hover:bg-glass-strong hover:text-fg")}>
                    <span className="block truncate">{r.question}</span>
                    <span className="block text-xs text-muted">{STATUS_TEXT[r.status]} · {r.usage.steps ?? 0} steps</span>
                  </button>
                  <Button variant="ghost" size="icon" className="h-7 w-7 shrink-0" aria-label={`Delete run ${r.question}`}
                    disabled={remove.isPending || busy}
                    onClick={() => { if (window.confirm("Delete this run and its history?")) remove.mutate(r.id); }}>
                    <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
                  </Button>
                </li>
              ))}
            </ul>
          </nav>
        </Card>
      </div>

      <div className="space-y-4" aria-live="polite">
        {kbs.isError && <p role="alert" className="text-sm text-bad">{kbs.error.message}</p>}
        {noKbs && (
          <Card>
            <CardTitle>No knowledge base yet</CardTitle>
            <CardDescription>Create a knowledge base and upload documents first. <Link className="text-accent underline" href="/knowledge">Go to Knowledge Bases</Link></CardDescription>
          </Card>
        )}
        {!live.id && !busy && !noKbs && !live.error && (
          <Card>
            <CardTitle>Research with an agent{kb ? ` in “${kb.name}”` : ""}</CardTitle>
            <CardDescription>
              The agent searches and reads your documents step by step until it can answer, within the budgets you set.
              Built-in tools are read-only. Connected MCP tools wait for your approval unless an administrator marked
              them read-only (<Link className="text-accent underline" href="/mcp">MCP Tools</Link>). Every step is saved.
            </CardDescription>
          </Card>
        )}
        {live.error && <p role="alert" className="text-sm text-bad">{live.error}</p>}

        {(run || busy) && (
          <Card className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle className="text-base">{run ? STATUS_TEXT[run.status] : "Running…"}</CardTitle>
              {run?.stop_reason && <Badge>{describeStop(run.stop_reason)}</Badge>}
              {run && <span className="text-xs text-muted">{run.model}</span>}
            </div>
            {meters && (
              <dl className="grid gap-2 sm:grid-cols-2" aria-label="Budget used">
                {meters.map((m) => (
                  <div key={m.label}>
                    <dt className="flex justify-between text-xs text-muted"><span>{m.label}</span><span>{m.text}</span></dt>
                    <dd>
                      <div className="mt-1 h-1.5 rounded-full bg-glass-strong" role="meter" aria-label={m.label}
                        aria-valuemin={0} aria-valuemax={m.limit} aria-valuenow={m.used}>
                        <div className={cn("h-full rounded-full", m.fraction >= 1 ? "bg-bad" : "bg-accent")} style={{ width: `${m.fraction * 100}%` }} />
                      </div>
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </Card>
        )}

        {live.approval && (
          <Card className="space-y-3 border-warn/40" role="region" aria-label="Approval needed">
            <div className="flex items-center gap-2">
              <ShieldAlert aria-hidden="true" className="h-4 w-4 text-warn" />
              <CardTitle className="text-base">The agent wants to run “{live.approval.tool}”</CardTitle>
            </div>
            <CardDescription>
              {live.approval.tool.startsWith("mcp_")
                ? "This is an external MCP tool that is not marked read-only, so it only runs if you approve it."
                : "This action has side effects, so it only runs if you approve it."}
            </CardDescription>
            <pre className="overflow-x-auto rounded-lg bg-glass-strong p-2 text-xs">{JSON.stringify(live.approval.input, null, 2)}</pre>
            <div className="flex gap-2">
              <Button onClick={() => decide(true)} disabled={busy}><Check aria-hidden="true" className="h-4 w-4" /> Approve</Button>
              <Button variant="outline" onClick={() => decide(false)} disabled={busy}><Ban aria-hidden="true" className="h-4 w-4" /> Deny</Button>
            </div>
          </Card>
        )}

        {live.steps.length > 0 && (
          <ol className="space-y-2" aria-label="Agent steps">
            {live.steps.map((s) => <StepItem key={s.step} step={s} />)}
          </ol>
        )}

        {live.answer && (
          <Card className="space-y-3" role="region" aria-label="Agent answer">
            <CardTitle className="text-base">Answer</CardTitle>
            <p className="whitespace-pre-wrap text-sm">
              {segmentAnswer(live.answer.answer).map((seg, i) => seg.kind === "text"
                ? <span key={i}>{seg.text}</span>
                : <sup key={i} className="mx-0.5 rounded bg-accent/15 px-1 text-[0.7rem] text-accent">{seg.id}</sup>)}
            </p>
            {live.answer.status === "insufficient_evidence" && (
              <p className="text-xs text-muted">The agent did not find enough evidence in the documents to answer.</p>
            )}
            {describeVerification(live.answer.verification) && (
              <p className="text-xs text-muted">{describeVerification(live.answer.verification)}</p>
            )}
            {live.answer.citations.length > 0 && (
              <ul className="space-y-1 text-xs" aria-label="Cited sources">
                {live.answer.citations.map((c) => (
                  <li key={c.source}><span className="font-medium text-fg">[{c.source}]</span> {c.url
                    ? <a className="text-accent underline" href={c.url} target="_blank" rel="noopener noreferrer nofollow">{c.title}</a>
                    : citationLabel(c)}
                    {c.kind === "tool" && c.tool && <span className="text-muted"> (from the {c.tool} tool)</span>}
                    {c.kind === "data" && (
                      <>
                        <TableView text={c.excerpt} />
                        {c.sql && <SqlBlock sql={c.sql} label={`SQL behind ${c.source}`} />}
                      </>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}
      </div>
    </div>
  );
}

const STEP_TONE: Record<AgentStep["status"], string> = {
  ok: "text-ok", error: "text-bad", refused: "text-warn", awaiting_approval: "text-warn", denied: "text-bad",
};

export function StepItem({ step }: { step: AgentStep }) {
  return (
    <li className="glass rounded-xl p-3 text-sm">
      <details open={step.kind !== "answer"}>
        <summary className="flex cursor-pointer flex-wrap items-center gap-2">
          <span className="text-xs text-muted">#{step.step}</span>
          <span className="font-medium">{stepTitle(step)}</span>
          <span className={cn("text-xs", STEP_TONE[step.status])}>{step.status.replace("_", " ")}</span>
          {step.passages > 0 && <span className="text-xs text-muted">{step.passages} passage{step.passages === 1 ? "" : "s"}</span>}
          {step.duration_ms > 0 && <span className="text-xs text-muted">{(step.duration_ms / 1000).toFixed(1)} s</span>}
        </summary>
        {step.note && <p className="mt-2 text-xs text-muted">{step.note}</p>}
        {step.observation && step.kind !== "answer" && (
          <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-glass-strong p-2 text-xs">{step.observation}</pre>
        )}
      </details>
    </li>
  );
}
