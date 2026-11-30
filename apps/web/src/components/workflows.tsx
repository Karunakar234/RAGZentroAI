"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, Check, CircleStop, LayoutTemplate, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { fetchModels } from "@/components/playground";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { getJson, send } from "@/lib/knowledge";
import { pickModel } from "@/lib/preferences";
import { cn } from "@/lib/utils";
import {
  CATALOG, isActive, preview, type Run, RUN_STATUS_TEXT, type RunStatus, STEP_TONE, type Template, type Workflow, type WorkflowSummary,
} from "@/lib/workflows";

const STATUS_TONE: Record<RunStatus, "ok" | "bad" | "neutral" | "warn" | "accent"> = {
  queued: "neutral", running: "accent", awaiting_approval: "warn", succeeded: "ok", failed: "bad", stopped: "neutral",
};

export function StatusBadge({ status }: { status: RunStatus }) {
  return <Badge tone={STATUS_TONE[status]}>{RUN_STATUS_TEXT[status]}</Badge>;
}

/** The Workflow Builder's start page: workflows, a blank one, and recent runs. */
export function WorkflowList() {
  const qc = useQueryClient();
  const router = useRouter();
  const list = useQuery({ queryKey: ["workflows"], queryFn: () => getJson<{ data: WorkflowSummary[] }>("/api/workflows").then((r) => r.data) });
  const runs = useQuery({ queryKey: ["workflow-runs"], queryFn: () => getJson<{ data: Run[] }>("/api/workflow-runs").then((r) => r.data),
    refetchInterval: (q) => (q.state.data?.some((r) => isActive(r.status)) ? 2000 : false) });
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: async () => (await (await send("/api/workflows", "POST", { name: name.trim() })).json()) as Workflow,
    onSuccess: async (wf) => {
      await qc.invalidateQueries({ queryKey: ["workflows"] });
      router.push(`/workflows/${wf.id}`);
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => send(`/api/workflows/${id}`, "DELETE"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workflows"] }),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (name.trim()) create.mutate();
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
      <div className="space-y-4">
        <Card className="space-y-3">
          <form onSubmit={submit} className="flex flex-wrap items-end gap-2" aria-label="New workflow">
            <label className="block min-w-0 flex-1 text-xs font-medium text-muted">Name
              <input className={cn(fieldClass, "mt-1")} maxLength={100} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Weekly policy digest" />
            </label>
            <Button type="submit" disabled={!name.trim() || create.isPending}><Plus aria-hidden="true" className="h-4 w-4" /> New workflow</Button>
            <Link href="/workflow-templates" className="inline-flex h-9 items-center gap-1 rounded-xl px-3 text-sm text-accent underline">
              <LayoutTemplate aria-hidden="true" className="h-4 w-4" /> Start from a template
            </Link>
          </form>
          {create.isError && <p role="alert" className="text-xs text-bad">{create.error.message}</p>}
        </Card>
        <Card>
          <CardTitle className="text-sm">Workflows</CardTitle>
          {list.isError && <p role="alert" className="mt-2 text-xs text-bad">{list.error.message}</p>}
          {list.data?.length === 0 && <p className="mt-2 text-xs text-muted">No workflows yet.</p>}
          <ul className="mt-2 divide-y divide-glass-border" aria-label="Workflows">
            {(list.data ?? []).map((w) => (
              <li key={w.id} className="flex flex-wrap items-center gap-2 py-2">
                <Link href={`/workflows/${w.id}`} className="min-w-0 flex-1 truncate text-sm font-medium text-accent underline">{w.name}</Link>
                {w.published_version ? <Badge tone="ok">v{w.published_version} published</Badge> : <Badge>draft only</Badge>}
                {w.active_triggers > 0 && <Badge tone="accent">{w.active_triggers} trigger{w.active_triggers === 1 ? "" : "s"}</Badge>}
                {w.last_status && <StatusBadge status={w.last_status} />}
                <Button variant="ghost" size="icon" aria-label={`Delete workflow ${w.name}`} disabled={remove.isPending}
                  onClick={() => { if (window.confirm(`Delete “${w.name}” with its versions, runs and triggers?`)) remove.mutate(w.id); }}>
                  <Trash2 aria-hidden="true" className="h-4 w-4" />
                </Button>
              </li>
            ))}
          </ul>
        </Card>
      </div>
      <Card className="h-fit">
        <CardTitle className="text-sm">Recent runs</CardTitle>
        {runs.data?.length === 0 && <p className="mt-2 text-xs text-muted">No runs yet.</p>}
        <ul className="mt-2 space-y-2 text-sm" aria-label="Recent runs">
          {(runs.data ?? []).slice(0, 15).map((r) => {
            const wf = list.data?.find((w) => w.id === r.workflow_id);
            return (
              <li key={r.id} className="flex items-center gap-2">
                <Link className="min-w-0 flex-1 truncate text-accent underline" href={`/workflows/${r.workflow_id}?run=${r.id}`}>{wf?.name ?? "Workflow"}</Link>
                <span className="text-xs text-muted">{r.trigger}</span>
                <StatusBadge status={r.status} />
              </li>
            );
          })}
        </ul>
      </Card>
    </div>
  );
}

/** Ready-made workflows: pick one, a knowledge base and a model. */
export function WorkflowTemplates() {
  const router = useRouter();
  const templates = useQuery({ queryKey: ["workflow-templates"], queryFn: () => getJson<{ data: Template[] }>("/api/workflow-templates").then((r) => r.data) });
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  const chatModels = (models.data?.data ?? []).filter((m) => m.capabilities.chat);
  const [kbId, setKbId] = useState("");
  const [model, setModel] = useState("");
  const activeKb = kbId || kbs.data?.[0]?.id || "";
  const activeModel = model || pickModel(chatModels.map((m) => m.id));
  const create = useMutation({
    mutationFn: async (t: Template) => (await (await send("/api/workflows", "POST", {
      name: `${t.name} ${new Date().toISOString().slice(0, 16).replace("T", " ")}`,
      description: t.description, template: { key: t.key, knowledge_base_id: activeKb, model: activeModel },
    })).json()) as Workflow,
    onSuccess: (wf) => router.push(`/workflows/${wf.id}`),
  });

  return (
    <div className="space-y-4">
      <Card className="grid gap-3 sm:grid-cols-2">
        <label className="block text-xs font-medium text-muted">Knowledge base
          <select className={cn(fieldClass, "mt-1")} value={activeKb} onChange={(e) => setKbId(e.target.value)}>
            {(kbs.data ?? []).map((k) => <option key={k.id} value={k.id}>{k.name}</option>)}
          </select>
        </label>
        <label className="block text-xs font-medium text-muted">Model
          <select className={cn(fieldClass, "mt-1")} value={activeModel} onChange={(e) => setModel(e.target.value)}>
            {chatModels.map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
          </select>
        </label>
        {kbs.data?.length === 0 && <p className="text-sm text-muted sm:col-span-2">Create a knowledge base first (<Link className="text-accent underline" href="/knowledge">Knowledge Bases</Link>).</p>}
      </Card>
      {create.isError && <p role="alert" className="text-sm text-bad">{create.error.message}</p>}
      <ul className="grid gap-4 md:grid-cols-2" aria-label="Templates">
        {(templates.data ?? []).map((t) => (
          <li key={t.key}>
            <Card className="flex h-full flex-col gap-2">
              <CardTitle className="text-base">{t.name}</CardTitle>
              <CardDescription>{t.description}</CardDescription>
              <p className="flex flex-wrap gap-1">{t.node_types.map((n) => <Badge key={n}>{CATALOG[n].label}</Badge>)}</p>
              <Button className="mt-auto w-fit" disabled={!activeKb || !activeModel || create.isPending} onClick={() => create.mutate(t)}>
                Use “{t.name}”
              </Button>
            </Card>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** One run: status, usage, every node's step and pending approvals (polled while it is active). */
export function RunView({ runId, onClose }: { runId: string; onClose?: () => void }) {
  const qc = useQueryClient();
  const run = useQuery({
    queryKey: ["workflow-run", runId],
    queryFn: () => getJson<Run>(`/api/workflow-runs/${runId}`),
    refetchInterval: (q) => (isActive(q.state.data?.status) ? 1500 : false),
  });
  const decide = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) => send(`/api/workflow-runs/${runId}/approvals/${id}`, "POST", { approve }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workflow-run", runId] }),
  });
  const stop = useMutation({
    mutationFn: () => send(`/api/workflow-runs/${runId}/stop`, "POST"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workflow-run", runId] }),
  });
  const r = run.data;
  if (run.isError) return <p role="alert" className="text-sm text-bad">{run.error.message}</p>;
  if (!r) return <p className="text-sm text-muted">Loading the run…</p>;
  const pending = r.approvals?.find((a) => a.status === "pending");
  const order = (r.graph?.nodes ?? []).map((n) => n.id);
  const steps = [...(r.steps ?? [])].sort((a, b) => order.indexOf(a.node_id) - order.indexOf(b.node_id));

  return (
    <Card className="space-y-3" role="region" aria-label="Run">
      <div className="flex flex-wrap items-center gap-2">
        <CardTitle className="text-base">Run{r.version ? ` of v${r.version}` : ""}</CardTitle>
        <StatusBadge status={r.status} />
        <span className="text-xs text-muted">{r.trigger}</span>
        {isActive(r.status) && (
          <Button size="sm" variant="outline" onClick={() => stop.mutate()} disabled={stop.isPending}><CircleStop aria-hidden="true" className="h-3.5 w-3.5" /> Stop</Button>
        )}
        {onClose && <Button size="sm" variant="ghost" className="ml-auto" onClick={onClose}>Close</Button>}
      </div>
      <p className="text-xs text-muted">
        {r.usage.steps ?? 0} steps · {r.usage.model_calls ?? 0} model calls · {(r.usage.tokens ?? 0).toLocaleString("en-US")} tokens
        · {((r.usage.elapsed_ms ?? 0) / 1000).toFixed(1)} s{(r.usage.cost_usd ?? 0) > 0 ? ` · $${(r.usage.cost_usd ?? 0).toFixed(4)}` : ""}
      </p>
      {r.error && <p role="alert" className="text-sm text-bad">{r.error}</p>}
      {pending && (
        <div className="space-y-2 rounded-xl border border-warn/40 p-3" role="region" aria-label="Approval needed">
          <p className="text-sm font-medium">“{pending.node_id}” needs your approval</p>
          <p className="text-sm">{pending.request.message ?? (pending.request.tool ? `Run the tool “${pending.request.tool}”` : "Continue?")}</p>
          {pending.request.input !== undefined && <pre className="overflow-x-auto rounded-lg bg-glass-strong p-2 text-xs" tabIndex={0}>{JSON.stringify(pending.request.input, null, 2)}</pre>}
          <div className="flex gap-2">
            <Button onClick={() => decide.mutate({ id: pending.id, approve: true })} disabled={decide.isPending}><Check aria-hidden="true" className="h-4 w-4" /> Approve</Button>
            <Button variant="outline" onClick={() => decide.mutate({ id: pending.id, approve: false })} disabled={decide.isPending}><Ban aria-hidden="true" className="h-4 w-4" /> Deny</Button>
          </div>
        </div>
      )}
      <ol className="space-y-1 text-sm" aria-label="Steps">
        {steps.map((s) => (
          <li key={s.node_id} className="rounded-lg bg-glass-strong px-2 py-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{s.node_id}</span>
              <span className="text-xs text-muted">{CATALOG[s.node_type]?.label ?? s.node_type}</span>
              <Badge tone={STEP_TONE[s.status]}>{s.status}</Badge>
              {s.duration_ms > 0 && <span className="text-xs text-muted">{(s.duration_ms / 1000).toFixed(2)} s</span>}
              {(s.usage?.model_calls ?? 0) > 0 && <span className="text-xs text-muted">{s.usage.model_calls} model call{s.usage.model_calls === 1 ? "" : "s"}</span>}
              {s.child_kind === "agent_run" && s.child_id && <Link className="text-xs text-accent underline" href={`/agents?run=${s.child_id}`}>agent run</Link>}
              {s.child_kind === "orchestration" && s.child_id && <Link className="text-xs text-accent underline" href={`/executions`}>team run</Link>}
            </div>
            {s.status !== "skipped" && s.output != null && <p className="mt-1 break-words text-xs text-muted">{preview(s.output)}</p>}
          </li>
        ))}
      </ol>
      {r.output && (
        <div>
          <p className="text-xs font-medium text-muted">Output</p>
          <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-glass-strong p-2 text-xs" tabIndex={0} aria-label="Run output">{JSON.stringify(r.output.value, null, 2)}</pre>
        </div>
      )}
    </Card>
  );
}
