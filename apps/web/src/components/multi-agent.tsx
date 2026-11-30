"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, Check, CircleStop, ListChecks, Play, Plus, RotateCw, ShieldAlert, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type FormEvent, useEffect, useRef, useState } from "react";

import { StepItem } from "@/components/agent-runs";
import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { fetchModels } from "@/components/playground";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { budgetMeters, clampBudgets, DEFAULT_BUDGETS, describeStop, STATUS_TEXT } from "@/lib/agents";
import { getJson, send } from "@/lib/knowledge";
import { readProblem } from "@/lib/models";
import {
  type AgentNode, applyOrchEvent, citationAgent, clampShared, DEFAULT_SHARED, EMPTY_ORCH, fromTree, type LiveOrchestration,
  MAX_PLAN_STEPS, ORCH_STATUS_TEXT, type Orchestration, type OrchestrationTree, planErrors, type PlanStep, ROLE_HELP, ROLE_TEXT,
} from "@/lib/orchestrations";
import { citationLabel, describeVerification, segmentAnswer } from "@/lib/rag";
import { parseSse } from "@/lib/sse";
import { pickModel } from "@/lib/preferences";
import { cn } from "@/lib/utils";

const PLAN_ROLES: PlanStep["role"][] = ["researcher", "analyst", "operator"];

/** POST and fold the streamed events into page state. Shared by the workspace's actions. */
function useOrchestrationStream(kbId: string) {
  const qc = useQueryClient();
  const [live, setLive] = useState<LiveOrchestration>(EMPTY_ORCH);
  const [busy, setBusy] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  async function stream(url: string, body: unknown, initial: LiveOrchestration) {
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
        setLive((s) => applyOrchEvent(s, ev.event, data));
      }
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === "AbortError";
      setLive((s) => ({ ...s, error: aborted ? "Disconnected. The run stops before its next step." : "The connection was interrupted." }));
    } finally {
      setBusy(false);
      abortRef.current = null;
      await qc.invalidateQueries({ queryKey: ["orchestrations"] });
    }
  }
  return { live, setLive, busy, stream, abortRef, kbId };
}

export function MultiAgentWorkspace() {
  const params = useSearchParams();
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  const chatModels = (models.data?.data ?? []).filter((m) => m.capabilities.chat);

  const [kbId, setKbId] = useState(params.get("kb") ?? "");
  const [model, setModel] = useState("");
  const [task, setTask] = useState("");
  const [review, setReview] = useState(true);
  const [shared, setShared] = useState(DEFAULT_SHARED);
  const [perAgent, setPerAgent] = useState(DEFAULT_BUDGETS);
  const activeKb = kbId || kbs.data?.[0]?.id || "";
  const activeModel = model || pickModel(chatModels.map((m) => m.id));
  const { live, setLive, busy, stream, abortRef } = useOrchestrationStream(activeKb);
  const [edits, setEdits] = useState<{ id: string; plan: PlanStep[] } | null>(null);

  const runParam = params.get("run");
  useEffect(() => {
    if (!runParam) return;
    void getJson<OrchestrationTree>(`/api/orchestrations/${runParam}`).then((t) => { setLive(fromTree(t)); setTask(t.task); })
      .catch(() => setLive({ ...EMPTY_ORCH, error: "That run could not be loaded." }));
  }, [runParam, setLive]);

  // the plan being reviewed: the server's plan until the user edits it
  const draft = live.orch?.status === "awaiting_plan" && live.id
    ? (edits?.id === live.id ? edits.plan : live.plan) : null;
  const setDraft = (plan: PlanStep[]) => { if (live.id) setEdits({ id: live.id, plan }); };

  function start(e: FormEvent) {
    e.preventDefault();
    const t = task.trim();
    if (!t || busy || !activeKb || !activeModel) return;
    void stream(`/api/knowledge-bases/${activeKb}/orchestrations`, {
      task: t, model: activeModel, review_plan: review, budgets: clampShared(shared), agent_budgets: clampBudgets(perAgent),
    }, EMPTY_ORCH);
  }

  const errors = draft ? planErrors(draft) : [];
  function runPlan() {
    if (!live.id || !draft || errors.length || busy) return;
    const edited = JSON.stringify(draft) !== JSON.stringify(live.plan);
    void stream(`/api/orchestrations/${live.id}/plan`, { steps: edited ? draft : null, stream: true }, { ...live, error: null });
  }

  function decide(approve: boolean) {
    if (!live.id || !live.approval || busy) return;
    void stream(`/api/orchestrations/${live.id}/approvals/${live.approval.id}`, { approve, stream: true },
      { ...live, approval: null, error: null });
  }

  async function stop() {
    abortRef.current?.abort();
    if (!live.id) return;
    const res = await fetch(`/api/orchestrations/${live.id}/stop`, { method: "POST" });
    if (!res.ok) return;
    const data = (await res.json()) as Record<string, unknown>;
    setLive((s) => applyOrchEvent(s, "done", data));
  }

  const noKbs = kbs.isSuccess && kbs.data.length === 0;
  const orch = live.orch;

  return (
    <div className="grid gap-6 lg:grid-cols-[18rem_1fr]">
      <Card className="h-fit space-y-3">
        <form onSubmit={start} className="space-y-3" aria-label="Start a multi-agent run">
          <label className="block text-xs font-medium text-muted">
            Knowledge base
            <select className={cn(fieldClass, "mt-1")} value={activeKb} disabled={busy}
              onChange={(e) => { setKbId(e.target.value); setLive(EMPTY_ORCH); }}>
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
            <textarea aria-label="Task for the team" rows={4} maxLength={4000} value={task} disabled={busy || noKbs}
              onChange={(e) => setTask(e.target.value)} className={cn(fieldClass, "mt-1 resize-y")}
              placeholder="e.g. What is the refund window, and what were last quarter's sales by region?" />
          </label>
          <label className="flex items-center gap-2 text-xs text-muted">
            <input type="checkbox" checked={review} disabled={busy} onChange={(e) => setReview(e.target.checked)} />
            Let me review the plan first
          </label>
          <details className="text-xs text-muted">
            <summary className="cursor-pointer">Budgets</summary>
            <BudgetInputs title="Shared by all agents" value={shared} onChange={setShared} disabled={busy} prefix="Shared" />
            <BudgetInputs title="Per agent" value={perAgent} onChange={setPerAgent} disabled={busy} prefix="Per agent" />
          </details>
          {busy ? (
            <Button type="button" variant="outline" className="w-full" onClick={() => void stop()}>
              <CircleStop aria-hidden="true" className="h-4 w-4" /> Stop
            </Button>
          ) : (
            <Button type="submit" className="w-full" disabled={!task.trim() || !activeKb || !activeModel}>
              <Play aria-hidden="true" className="h-4 w-4" /> {review ? "Plan" : "Run team"}
            </Button>
          )}
        </form>
        <p className="text-xs text-muted">
          Past runs are in <Link className="text-accent underline" href="/executions">Execution History</Link>.
        </p>
      </Card>

      <div className="space-y-4" aria-live="polite">
        {noKbs && (
          <Card>
            <CardTitle>No knowledge base yet</CardTitle>
            <CardDescription>Create a knowledge base first. <Link className="text-accent underline" href="/knowledge">Go to Knowledge Bases</Link></CardDescription>
          </Card>
        )}
        {!live.id && !busy && !noKbs && !live.error && (
          <Card>
            <CardTitle>A team of specialist agents</CardTitle>
            <CardDescription>
              A supervisor splits your task into up to {MAX_PLAN_STEPS} steps for a researcher ({ROLE_HELP.researcher}), a data
              analyst ({ROLE_HELP.analyst}) and a tool operator ({ROLE_HELP.operator}). Each only gets its own tools and its
              own step. A verifier checks the combined answer and sends unsupported claims back once.
            </CardDescription>
          </Card>
        )}
        {live.error && <p role="alert" className="text-sm text-bad">{live.error}</p>}
        {(orch || busy) && <OrchestrationHeader live={live} busy={busy} onResume={() => live.id &&
          void stream(`/api/orchestrations/${live.id}/resume`, { stream: true }, { ...live, error: null })} />}

        {draft && (
          <Card className="space-y-3" role="region" aria-label="Review the plan">
            <div className="flex items-center gap-2">
              <ListChecks aria-hidden="true" className="h-4 w-4 text-accent" />
              <CardTitle className="text-base">Review the plan</CardTitle>
            </div>
            <CardDescription>Edit, add or remove steps, then run. Nothing runs until you do.</CardDescription>
            <ol className="space-y-2">
              {draft.map((s, i) => (
                <li key={i} className="flex flex-wrap items-start gap-2">
                  <span className="mt-2 text-xs text-muted">{i + 1}.</span>
                  <select aria-label={`Step ${i + 1} specialist`} className={cn(fieldClass, "w-36")} value={s.role} disabled={busy}
                    onChange={(e) => setDraft(draft.map((d, j) => j === i ? { ...d, role: e.target.value as PlanStep["role"] } : d))}>
                    {PLAN_ROLES.map((r) => <option key={r} value={r}>{ROLE_TEXT[r]}</option>)}
                  </select>
                  <input aria-label={`Step ${i + 1} task`} className={cn(fieldClass, "min-w-0 flex-1")} value={s.task} maxLength={600}
                    disabled={busy} onChange={(e) => setDraft(draft.map((d, j) => j === i ? { ...d, task: e.target.value } : d))} />
                  <Button variant="ghost" size="icon" aria-label={`Remove step ${i + 1}`} disabled={busy || draft.length === 1}
                    onClick={() => setDraft(draft.filter((_, j) => j !== i))}><X aria-hidden="true" className="h-4 w-4" /></Button>
                </li>
              ))}
            </ol>
            {errors.map((e) => <p key={e} className="text-xs text-bad">{e}</p>)}
            <div className="flex flex-wrap gap-2">
              <Button onClick={runPlan} disabled={busy || errors.length > 0}><Play aria-hidden="true" className="h-4 w-4" /> Run plan</Button>
              <Button variant="outline" disabled={busy || draft.length >= MAX_PLAN_STEPS}
                onClick={() => setDraft([...draft, { role: "researcher", task: "" }])}><Plus aria-hidden="true" className="h-4 w-4" /> Add step</Button>
              <Button variant="ghost" disabled={busy} onClick={() => void stop()}>Discard</Button>
            </div>
          </Card>
        )}

        {live.approval && (
          <Card className="space-y-3 border-warn/40" role="region" aria-label="Approval needed">
            <div className="flex items-center gap-2">
              <ShieldAlert aria-hidden="true" className="h-4 w-4 text-warn" />
              <CardTitle className="text-base">{ROLE_TEXT[live.approval.agent.role]} wants to run “{live.approval.tool}”</CardTitle>
            </div>
            <CardDescription>The whole team is paused. This action has side effects, so it only runs if you approve it.</CardDescription>
            <pre className="overflow-x-auto rounded-lg bg-glass-strong p-2 text-xs">{JSON.stringify(live.approval.input, null, 2)}</pre>
            <div className="flex gap-2">
              <Button onClick={() => decide(true)} disabled={busy}><Check aria-hidden="true" className="h-4 w-4" /> Approve</Button>
              <Button variant="outline" onClick={() => decide(false)} disabled={busy}><Ban aria-hidden="true" className="h-4 w-4" /> Deny</Button>
            </div>
          </Card>
        )}

        <AgentTree live={live} />
        <AnswerCard live={live} />
      </div>
    </div>
  );
}

function BudgetInputs<T extends { max_steps: number; max_model_calls: number; max_tokens: number; max_seconds: number; max_cost_usd: number }>(
  { title, value, onChange, disabled, prefix }: { title: string; value: T; onChange: (v: T) => void; disabled: boolean; prefix: string },
) {
  const fields: { key: keyof T & string; label: string; step: number }[] = [
    { key: "max_steps", label: "Steps", step: 1 }, { key: "max_model_calls", label: "Model calls", step: 1 },
    { key: "max_tokens", label: "Tokens", step: 1000 }, { key: "max_seconds", label: "Seconds", step: 5 },
    { key: "max_cost_usd", label: "Cost (USD)", step: 0.01 },
  ];
  return (
    <fieldset className="mt-2">
      <legend className="font-medium text-fg">{title}</legend>
      <div className="mt-1 grid grid-cols-2 gap-2">
        {fields.map((f) => (
          <label key={f.key} className="block">
            {f.label}
            <input type="number" className={cn(fieldClass, "mt-1")} aria-label={`${prefix}: ${f.label}`} disabled={disabled} step={f.step}
              value={Number(value[f.key])} onChange={(e) => onChange({ ...value, [f.key]: Number(e.target.value) })} />
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function OrchestrationHeader({ live, busy, onResume }: { live: LiveOrchestration; busy: boolean; onResume: () => void }) {
  const orch = live.orch;
  const meters = orch ? budgetMeters(orch.budgets, orch.usage) : null;
  const interrupted = !busy && orch?.status === "running";
  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <CardTitle className="text-base">{orch ? ORCH_STATUS_TEXT[orch.status] : "Planning…"}</CardTitle>
        {orch?.stop_reason && <Badge>{orch.stop_reason === "stopped_by_user" ? "Stopped by you" : describeStop(orch.stop_reason)}</Badge>}
        {orch && <span className="text-xs text-muted">{orch.model}</span>}
        {interrupted && (
          <Button size="sm" variant="outline" onClick={onResume}><RotateCw aria-hidden="true" className="h-3.5 w-3.5" /> Resume</Button>
        )}
      </div>
      {orch && <p className="text-sm">{orch.task}</p>}
      {meters && (
        <dl className="grid gap-2 sm:grid-cols-2" aria-label="Shared budget used">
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
  );
}

function AgentTree({ live }: { live: LiveOrchestration }) {
  if (live.plan.length === 0 && live.agents.length === 0) return null;
  const waiting = live.plan.map((p, i) => ({ p, i })).filter(({ i }) => !live.agents.some((a) => a.step_index === i));
  return (
    <section aria-label="Agent tree" className="space-y-2">
      <h2 className="text-sm font-semibold">Supervisor</h2>
      <ol className="space-y-2 border-l border-glass-strong pl-4">
        {live.agents.map((a) => <AgentItem key={a.key} agent={a} />)}
        {live.orch?.status !== "awaiting_plan" && waiting.map(({ p, i }) => (
          <li key={`wait-${i}`} className="glass rounded-xl p-3 text-sm text-muted">
            <span className="font-medium">{ROLE_TEXT[p.role]}</span> · step {i + 1} · waiting — {p.task}
          </li>
        ))}
      </ol>
      {live.sentBack.length > 0 && (
        <p className="text-xs text-muted">The verifier sent {live.sentBack.length} unsupported claim{live.sentBack.length === 1 ? "" : "s"} back for more evidence.</p>
      )}
    </section>
  );
}

function AgentItem({ agent }: { agent: AgentNode }) {
  const status = STATUS_TEXT[agent.status as keyof typeof STATUS_TEXT] ?? agent.status;
  return (
    <li className="glass rounded-xl p-3 text-sm">
      <details open>
        <summary className="flex cursor-pointer flex-wrap items-center gap-2">
          <Badge>{ROLE_TEXT[agent.role]}</Badge>
          {agent.role !== "verifier" && <span className="text-xs text-muted">step {agent.step_index + 1}</span>}
          <span className="min-w-0 flex-1 truncate">{agent.task}</span>
          <span className="text-xs text-muted">{status}{agent.stop_reason ? ` · ${describeStop(agent.stop_reason)}` : ""}</span>
        </summary>
        {agent.steps.length > 0 && (
          <ol className="mt-2 space-y-2" aria-label={`${ROLE_TEXT[agent.role]} steps`}>
            {agent.steps.map((s) => <StepItem key={s.step} step={s} />)}
          </ol>
        )}
      </details>
    </li>
  );
}

function AnswerCard({ live }: { live: LiveOrchestration }) {
  const answer = live.answer;
  if (!answer) return null;
  const verdict = describeVerification(answer.verification);
  return (
    <Card className="space-y-3" role="region" aria-label="Team answer">
      <CardTitle className="text-base">Answer</CardTitle>
      <p className="whitespace-pre-wrap text-sm">
        {segmentAnswer(answer.content).map((seg, i) => seg.kind === "text"
          ? <span key={i}>{seg.text}</span>
          : <sup key={i} className="mx-0.5 rounded bg-accent/15 px-1 text-[0.7rem] text-accent">{seg.id}</sup>)}
      </p>
      {answer.status === "insufficient_evidence" && <p className="text-xs text-muted">The team did not find enough evidence to answer.</p>}
      {verdict && <p className="text-xs text-muted">{verdict}</p>}
      {answer.citations.length > 0 && (
        <ul className="space-y-1 text-xs" aria-label="Cited sources">
          {answer.citations.map((c) => (
            <li key={c.source}>
              <span className="font-medium text-fg">[{c.source}]</span> {c.url
                ? <a className="text-accent underline" href={c.url} target="_blank" rel="noopener noreferrer nofollow">{c.title}</a>
                : citationLabel(c)}
              {citationAgent(c) && <span className="text-muted"> · found by {citationAgent(c)}</span>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

/** Execution History: every multi-agent run, opened as its agent tree. */
export function ExecutionHistory() {
  const qc = useQueryClient();
  const list = useQuery({
    queryKey: ["orchestrations"],
    queryFn: () => getJson<{ data: Orchestration[] }>("/api/orchestrations").then((r) => r.data),
  });
  const [openId, setOpenId] = useState<string | null>(null);
  const tree = useQuery({
    queryKey: ["orchestration", openId],
    queryFn: () => getJson<OrchestrationTree>(`/api/orchestrations/${openId}`),
    enabled: Boolean(openId),
  });
  const remove = useMutation({
    mutationFn: (id: string) => send(`/api/orchestrations/${id}`, "DELETE"),
    onSuccess: async (_r, id) => {
      if (id === openId) setOpenId(null);
      await qc.invalidateQueries({ queryKey: ["orchestrations"] });
    },
  });
  const live = tree.data ? fromTree(tree.data) : null;

  return (
    <div className="grid gap-6 lg:grid-cols-[20rem_1fr]">
      <Card className="h-fit">
        <CardTitle className="text-sm">Multi-agent runs</CardTitle>
        {list.isError && <p role="alert" className="mt-2 text-xs text-bad">{list.error.message}</p>}
        {list.data?.length === 0 && (
          <p className="mt-2 text-xs text-muted">No runs yet. Start one in the <Link className="text-accent underline" href="/multi-agent">Multi-Agent Workspace</Link>.</p>
        )}
        <ul className="mt-2 space-y-1" aria-label="Execution history">
          {(list.data ?? []).map((o) => (
            <li key={o.id} className="flex items-center gap-1">
              <button type="button" onClick={() => setOpenId(o.id)} aria-current={o.id === openId ? "true" : undefined}
                className={cn("min-w-0 flex-1 rounded-lg px-2 py-1.5 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                  o.id === openId ? "bg-glass-strong text-fg" : "text-muted hover:bg-glass-strong hover:text-fg")}>
                <span className="block truncate">{o.task}</span>
                <span className="block text-xs text-muted">{ORCH_STATUS_TEXT[o.status]} · {o.plan.length} step{o.plan.length === 1 ? "" : "s"} · {o.usage.model_calls ?? 0} model calls</span>
              </button>
              <Button variant="ghost" size="icon" className="h-7 w-7 shrink-0" aria-label={`Delete run ${o.task}`} disabled={remove.isPending}
                onClick={() => { if (window.confirm("Delete this run and all its agents' history?")) remove.mutate(o.id); }}>
                <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
              </Button>
            </li>
          ))}
        </ul>
      </Card>
      <div className="space-y-4">
        {!openId && <Card><CardTitle>Pick a run</CardTitle><CardDescription>See its plan, every agent’s steps, handoffs and which agent found each citation.</CardDescription></Card>}
        {tree.isError && <p role="alert" className="text-sm text-bad">{tree.error.message}</p>}
        {live && (
          <>
            <OrchestrationHeader live={live} busy={false} onResume={() => undefined} />
            {(live.orch?.status === "awaiting_plan" || live.orch?.status === "awaiting_approval" || live.orch?.status === "running") && (
              <p className="text-sm">
                <Link className="text-accent underline" href={`/multi-agent?kb=${live.orch.knowledge_base_id}&run=${live.id}`}>Continue in the workspace</Link>
              </p>
            )}
            <AgentTree live={live} />
            <AnswerCard live={live} />
          </>
        )}
      </div>
    </div>
  );
}
