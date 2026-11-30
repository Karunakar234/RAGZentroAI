"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, CircleStop, FlaskConical, Play, Plus, RotateCcw, Trash2, Upload, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, use, useState } from "react";

import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { fetchModels } from "@/components/playground";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import {
  bestPerMetric, type Config, type Dataset, type DatasetSummary, describeConfig, type Experiment, type ExperimentStatus,
  type ExperimentSummary, formatDiff, formatMetric, formatP, type Gate, type GateVerdict, isActive, metricLabel,
  PROMOTION_TEXT, type Promotion, type PromotionStatus, parseThresholds, presentMetrics, STATUS_TEXT,
} from "@/lib/evaluation";
import { getJson, send } from "@/lib/knowledge";
import { pickModel } from "@/lib/preferences";
import { cn } from "@/lib/utils";

const STATUS_TONE: Record<ExperimentStatus, "ok" | "bad" | "neutral" | "accent"> = {
  queued: "neutral", running: "accent", completed: "ok", failed: "bad", stopped: "neutral",
};
const PROMOTION_TONE: Record<PromotionStatus, "ok" | "bad" | "neutral" | "warn"> = {
  pending: "warn", approved: "ok", denied: "bad", rolled_back: "neutral",
};
const STRATEGIES = ["", "vector", "keyword", "hybrid", "hybrid_rerank", "graph"] as const;
const SAMPLE_CSV = "question,expected_answer,expected_sources,evidence,should_refuse\n"
  + "How long do refunds take?,Within thirty days,policies,thirty days,false\n";

export function ExperimentBadge({ status }: { status: ExperimentStatus }) {
  return <Badge tone={STATUS_TONE[status]}>{STATUS_TEXT[status]}</Badge>;
}

function Verdict({ verdict }: { verdict: GateVerdict | null | undefined }) {
  if (!verdict) return <Badge>no verdict yet</Badge>;
  return verdict.passed ? <Badge tone="ok">Gate passed</Badge> : <Badge tone="bad">Gate failed</Badge>;
}

function useChatModels() {
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  return (models.data?.data ?? []).filter((m) => m.capabilities.chat).map((m) => m.id);
}

function Field({ label, children, className }: { label: string; children: React.ReactNode; className?: string }) {
  return <label className={cn("block min-w-0 text-xs font-medium text-muted", className)}>{label}<div className="mt-1">{children}</div></label>;
}

// ---------------------------------------------------------------- studio (start page)
/** Evaluation Studio: datasets, experiments, gates and promotions. */
export function EvaluationStudio() {
  const datasets = useQuery({ queryKey: ["eval-datasets"], queryFn: () => getJson<{ data: DatasetSummary[] }>("/api/eval-datasets").then((r) => r.data) });
  const experiments = useQuery({
    queryKey: ["eval-experiments"], queryFn: () => getJson<{ data: ExperimentSummary[] }>("/api/eval-experiments").then((r) => r.data),
    refetchInterval: (q) => (q.state.data?.some((e) => isActive(e.status)) ? 2000 : false),
  });
  return (
    <div className="space-y-6">
      <div className="grid gap-6 lg:grid-cols-2">
        <Datasets datasets={datasets.data ?? []} error={datasets.error?.message} />
        <NewExperiment datasets={datasets.data ?? []} />
      </div>
      <Card>
        <CardTitle className="text-sm">Experiments</CardTitle>
        {experiments.isError && <p role="alert" className="mt-2 text-xs text-bad">{experiments.error.message}</p>}
        {experiments.data?.length === 0 && <p className="mt-2 text-xs text-muted">No experiments yet.</p>}
        <ul className="mt-2 divide-y divide-glass-border" aria-label="Experiments">
          {(experiments.data ?? []).map((e) => (
            <li key={e.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <Link href={`/evaluation/experiments/${e.id}`} className="min-w-0 flex-1 truncate font-medium text-accent underline">{e.name}</Link>
              <span className="text-xs text-muted">{e.dataset_name} v{e.dataset_version} · {e.configs} config{e.configs === 1 ? "" : "s"}</span>
              {e.summary?.gate && <Verdict verdict={e.summary.gate} />}
              <ExperimentBadge status={e.status} />
            </li>
          ))}
        </ul>
      </Card>
      <div className="grid gap-6 lg:grid-cols-2">
        <Gates datasets={datasets.data ?? []} />
        <Promotions />
      </div>
    </div>
  );
}

function Datasets({ datasets, error }: { datasets: DatasetSummary[]; error?: string }) {
  const qc = useQueryClient();
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const [name, setName] = useState("");
  const [kbId, setKbId] = useState("");
  const [format, setFormat] = useState<"csv" | "json">("csv");
  const [text, setText] = useState(SAMPLE_CSV);
  const activeKb = kbId || kbs.data?.[0]?.id || "";
  const create = useMutation({
    mutationFn: async () => (await send("/api/eval-datasets", "POST", {
      name: name.trim(), knowledge_base_id: activeKb || null, import: { format, text },
    })).json() as Promise<Dataset>,
    onSuccess: async () => { setName(""); await qc.invalidateQueries({ queryKey: ["eval-datasets"] }); },
  });
  const remove = useMutation({
    mutationFn: (id: string) => send(`/api/eval-datasets/${id}`, "DELETE"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["eval-datasets"] }),
  });
  function submit(e: FormEvent) {
    e.preventDefault();
    if (name.trim() && text.trim()) create.mutate();
  }
  return (
    <Card className="space-y-3">
      <CardTitle className="text-sm">Datasets</CardTitle>
      {error && <p role="alert" className="text-xs text-bad">{error}</p>}
      {datasets.length === 0 && <p className="text-xs text-muted">No datasets yet. Import questions below, or create one from conversations through the API.</p>}
      <ul className="divide-y divide-glass-border" aria-label="Datasets">
        {datasets.map((d) => (
          <li key={d.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
            <Link href={`/evaluation/datasets/${d.id}`} className="min-w-0 flex-1 truncate font-medium text-accent underline">{d.name}</Link>
            <Badge>v{d.latest_version ?? 1} · {d.cases ?? 0} question{d.cases === 1 ? "" : "s"}</Badge>
            <Button variant="ghost" size="icon" aria-label={`Delete dataset ${d.name}`} disabled={remove.isPending}
              onClick={() => { if (window.confirm(`Delete “${d.name}” with its versions, experiments and gates?`)) remove.mutate(d.id); }}>
              <Trash2 aria-hidden="true" className="h-4 w-4" />
            </Button>
          </li>
        ))}
      </ul>
      <form onSubmit={submit} className="space-y-2 border-t border-glass-border pt-3" aria-label="New dataset">
        <div className="grid gap-2 sm:grid-cols-3">
          <Field label="Name"><input className={fieldClass} maxLength={100} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Policy questions" /></Field>
          <Field label="Knowledge base">
            <select className={fieldClass} value={activeKb} onChange={(e) => setKbId(e.target.value)}>
              {(kbs.data ?? []).map((k) => <option key={k.id} value={k.id}>{k.name}</option>)}
            </select>
          </Field>
          <Field label="Format">
            <select className={fieldClass} value={format} onChange={(e) => setFormat(e.target.value as "csv" | "json")}>
              <option value="csv">CSV</option><option value="json">JSON</option>
            </select>
          </Field>
        </div>
        <Field label="Questions (CSV: question, expected_answer, expected_sources, evidence, should_refuse; separate several sources with |)">
          <textarea className={cn(fieldClass, "h-28 font-mono text-xs")} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
        </Field>
        {create.isError && <p role="alert" className="text-xs text-bad">{create.error.message}</p>}
        <Button type="submit" disabled={!name.trim() || !text.trim() || create.isPending}><Upload aria-hidden="true" className="h-4 w-4" /> Import dataset</Button>
      </form>
    </Card>
  );
}

type ConfigRow = { label: string; strategy: string; k: number; min_score: number; model: string };

function toConfig(r: ConfigRow, fallbackModel: string): Config {
  return {
    label: r.label.trim() || undefined, k: r.k, min_score: r.min_score, model: r.model || fallbackModel,
    ...(r.strategy ? { strategy: r.strategy as Config["strategy"] } : {}),
  };
}

function ConfigEditor({ row, index, models, onChange, onRemove }: {
  row: ConfigRow; index: number; models: string[]; onChange: (r: ConfigRow) => void; onRemove?: () => void;
}) {
  const name = index === 0 ? "Baseline" : `Configuration ${index + 1}`;
  return (
    <fieldset className="grid gap-2 rounded-xl border border-glass-border p-2 sm:grid-cols-[1fr_1fr_4rem_5rem_1fr_auto]">
      <legend className="px-1 text-xs font-medium">{name}</legend>
      <Field label="Label"><input className={fieldClass} maxLength={40} value={row.label} placeholder={name} onChange={(e) => onChange({ ...row, label: e.target.value })} /></Field>
      <Field label="Strategy">
        <select className={fieldClass} value={row.strategy} onChange={(e) => onChange({ ...row, strategy: e.target.value })}>
          {STRATEGIES.map((s) => <option key={s} value={s}>{s || "knowledge base default"}</option>)}
        </select>
      </Field>
      <Field label="k"><input className={fieldClass} type="number" min={1} max={20} value={row.k} onChange={(e) => onChange({ ...row, k: Number(e.target.value) })} /></Field>
      <Field label="Min score"><input className={fieldClass} type="number" min={0} max={1} step={0.05} value={row.min_score} onChange={(e) => onChange({ ...row, min_score: Number(e.target.value) })} /></Field>
      <Field label="Model">
        <select className={fieldClass} value={row.model} onChange={(e) => onChange({ ...row, model: e.target.value })}>
          <option value="">default model</option>
          {models.map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
      </Field>
      <div className="flex items-end">
        {onRemove && <Button variant="ghost" size="icon" aria-label={`Remove ${name}`} onClick={onRemove}><X aria-hidden="true" className="h-4 w-4" /></Button>}
      </div>
    </fieldset>
  );
}

const NEW_ROW: ConfigRow = { label: "", strategy: "", k: 5, min_score: 0.25, model: "" };

function NewExperiment({ datasets }: { datasets: DatasetSummary[] }) {
  const router = useRouter();
  const models = useChatModels();
  const [datasetId, setDatasetId] = useState("");
  const [name, setName] = useState("");
  const [judge, setJudge] = useState("");
  const [rows, setRows] = useState<ConfigRow[]>([{ ...NEW_ROW }, { ...NEW_ROW, strategy: "hybrid", k: 8 }]);
  const activeDataset = datasetId || datasets[0]?.id || "";
  const fallback = pickModel(models);
  const create = useMutation({
    mutationFn: async () => (await send("/api/eval-experiments", "POST", {
      dataset_id: activeDataset, name: name.trim() || "Experiment", judge_model: judge || null,
      configs: rows.map((r) => toConfig(r, fallback)),
    })).json() as Promise<{ id: string }>,
    onSuccess: (e) => router.push(`/evaluation/experiments/${e.id}`),
  });
  function submit(e: FormEvent) {
    e.preventDefault();
    if (activeDataset && fallback) create.mutate();
  }
  return (
    <Card className="space-y-3">
      <CardTitle className="text-sm">New experiment</CardTitle>
      <CardDescription>Run a dataset against up to four configurations. Configuration 1 is the baseline the others are compared with.</CardDescription>
      <form onSubmit={submit} className="space-y-2" aria-label="New experiment">
        <div className="grid gap-2 sm:grid-cols-3">
          <Field label="Dataset">
            <select className={fieldClass} value={activeDataset} onChange={(e) => setDatasetId(e.target.value)}>
              {datasets.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
          </Field>
          <Field label="Name"><input className={fieldClass} maxLength={100} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Hybrid vs vector" /></Field>
          <Field label="Judge model (faithfulness, relevance)">
            <select className={fieldClass} value={judge} onChange={(e) => setJudge(e.target.value)}>
              <option value="">no judge</option>
              {models.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          </Field>
        </div>
        {rows.map((r, i) => (
          <ConfigEditor key={i} row={r} index={i} models={models}
            onChange={(next) => setRows(rows.map((x, j) => (j === i ? next : x)))}
            onRemove={i > 0 ? () => setRows(rows.filter((_, j) => j !== i)) : undefined} />
        ))}
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" disabled={rows.length >= 4} onClick={() => setRows([...rows, { ...NEW_ROW }])}><Plus aria-hidden="true" className="h-4 w-4" /> Add configuration</Button>
          <Button type="submit" disabled={!activeDataset || !fallback || create.isPending}><Play aria-hidden="true" className="h-4 w-4" /> Run experiment</Button>
        </div>
        {!fallback && <p className="text-xs text-muted">Add a chat model under Providers first.</p>}
        {create.isError && <p role="alert" className="text-xs text-bad">{create.error.message}</p>}
      </form>
    </Card>
  );
}

function Gates({ datasets }: { datasets: DatasetSummary[] }) {
  const qc = useQueryClient();
  const models = useChatModels();
  const gates = useQuery({ queryKey: ["eval-gates"], queryFn: () => getJson<{ data: Gate[] }>("/api/eval-gates").then((r) => r.data),
    refetchInterval: (q) => (q.state.data?.some((g) => g.last_status && isActive(g.last_status)) ? 2000 : false) });
  const [name, setName] = useState("");
  const [datasetId, setDatasetId] = useState("");
  const [thresholds, setThresholds] = useState("hit_rate >= 0.8\nlatency_ms <= 10000");
  const [cron, setCron] = useState("");
  const [formError, setFormError] = useState("");
  const activeDataset = datasetId || datasets[0]?.id || "";
  const invalidate = () => qc.invalidateQueries({ queryKey: ["eval-gates"] });
  const create = useMutation({
    mutationFn: (t: Record<string, number>) => send("/api/eval-gates", "POST", {
      dataset_id: activeDataset, name: name.trim(), thresholds: t, cron: cron.trim() || null,
      config: { label: "Gate", model: pickModel(models) },
    }),
    onSuccess: async () => { setName(""); await invalidate(); },
  });
  const run = useMutation({
    mutationFn: (id: string) => send(`/api/eval-gates/${id}/runs`, "POST"),
    onSuccess: async () => { await invalidate(); await qc.invalidateQueries({ queryKey: ["eval-experiments"] }); },
  });
  const toggle = useMutation({ mutationFn: (g: Gate) => send(`/api/eval-gates/${g.id}`, "PATCH", { enabled: !g.enabled }), onSuccess: invalidate });
  const remove = useMutation({ mutationFn: (id: string) => send(`/api/eval-gates/${id}`, "DELETE"), onSuccess: invalidate });
  function submit(e: FormEvent) {
    e.preventDefault();
    const parsed = parseThresholds(thresholds);
    if ("error" in parsed) { setFormError(parsed.error); return; }
    setFormError("");
    if (name.trim() && activeDataset) create.mutate(parsed.thresholds);
  }
  return (
    <Card className="space-y-3">
      <CardTitle className="text-sm">Regression gates</CardTitle>
      <CardDescription>Re-run a dataset on demand, on a schedule or from CI (POST /api/v1/eval-gates/&#123;id&#125;/runs) and fail when metrics drop below thresholds.</CardDescription>
      <ul className="divide-y divide-glass-border" aria-label="Gates">
        {(gates.data ?? []).map((g) => (
          <li key={g.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
            <span className="min-w-0 flex-1 truncate font-medium">{g.name}</span>
            <span className="text-xs text-muted">{g.cron ? `${g.cron} UTC` : "on demand"}</span>
            {g.last_status && isActive(g.last_status) ? <ExperimentBadge status={g.last_status} /> : <Verdict verdict={g.last_verdict} />}
            {g.last_experiment_id && <Link className="text-xs text-accent underline" href={`/evaluation/experiments/${g.last_experiment_id}`}>last run<span className="sr-only"> of {g.name}</span></Link>}
            <Button size="sm" variant="outline" disabled={run.isPending} onClick={() => run.mutate(g.id)} aria-label={`Run gate ${g.name}`}><Play aria-hidden="true" className="h-3.5 w-3.5" /> Run</Button>
            <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={g.enabled} onChange={() => toggle.mutate(g)} /> Enabled<span className="sr-only"> {g.name}</span></label>
            <Button variant="ghost" size="icon" aria-label={`Delete gate ${g.name}`} onClick={() => { if (window.confirm(`Delete the gate “${g.name}”?`)) remove.mutate(g.id); }}><Trash2 aria-hidden="true" className="h-4 w-4" /></Button>
          </li>
        ))}
      </ul>
      {(run.isError || toggle.isError) && <p role="alert" className="text-xs text-bad">{(run.error ?? toggle.error)?.message}</p>}
      <form onSubmit={submit} className="space-y-2 border-t border-glass-border pt-3" aria-label="New gate">
        <div className="grid gap-2 sm:grid-cols-3">
          <Field label="Name"><input className={fieldClass} maxLength={100} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Nightly policy check" /></Field>
          <Field label="Dataset">
            <select className={fieldClass} value={activeDataset} onChange={(e) => setDatasetId(e.target.value)}>
              {datasets.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
          </Field>
          <Field label="Schedule (cron, UTC, optional)"><input className={fieldClass} value={cron} onChange={(e) => setCron(e.target.value)} placeholder="0 3 * * *" /></Field>
        </div>
        <Field label="Thresholds (one per line; minimums, maximums for latency, tokens and cost)">
          <textarea className={cn(fieldClass, "h-16 font-mono text-xs")} value={thresholds} onChange={(e) => setThresholds(e.target.value)} spellCheck={false} />
        </Field>
        {(formError || create.isError) && <p role="alert" className="text-xs text-bad">{formError || create.error?.message}</p>}
        <Button type="submit" disabled={!name.trim() || !activeDataset || create.isPending}><Plus aria-hidden="true" className="h-4 w-4" /> Create gate</Button>
      </form>
    </Card>
  );
}

function Promotions() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["eval-promotions"], queryFn: () => getJson<{ data: Promotion[] }>("/api/eval-promotions").then((r) => r.data) });
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "deny" | "rollback" }) => action === "rollback"
      ? send(`/api/eval-promotions/${id}/rollback`, "POST")
      : send(`/api/eval-promotions/${id}/decision`, "POST", { approve: action === "approve" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["eval-promotions"] }),
  });
  return (
    <Card className="space-y-3">
      <CardTitle className="text-sm">Promotions</CardTitle>
      <CardDescription>A winning configuration changes a knowledge base&apos;s defaults only after someone approves it, and can be rolled back.</CardDescription>
      {list.data?.length === 0 && <p className="text-xs text-muted">No promotions yet.</p>}
      <ul className="divide-y divide-glass-border" aria-label="Promotions">
        {(list.data ?? []).map((p) => (
          <li key={p.id} className="space-y-1 py-2 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="min-w-0 flex-1 truncate font-medium">{p.knowledge_base_name ?? "Knowledge base"}</span>
              <Badge tone={PROMOTION_TONE[p.status]}>{PROMOTION_TEXT[p.status]}</Badge>
              {p.status === "pending" && (
                <>
                  <Button size="sm" disabled={act.isPending} onClick={() => act.mutate({ id: p.id, action: "approve" })}><Check aria-hidden="true" className="h-3.5 w-3.5" /> Approve</Button>
                  <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ id: p.id, action: "deny" })}><X aria-hidden="true" className="h-3.5 w-3.5" /> Deny</Button>
                </>
              )}
              {p.status === "approved" && (
                <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ id: p.id, action: "rollback" })}><RotateCcw aria-hidden="true" className="h-3.5 w-3.5" /> Roll back</Button>
              )}
            </div>
            <p className="break-words font-mono text-xs text-muted">{JSON.stringify(p.settings)}</p>
            <p className="text-xs text-muted">Requested by {p.requested_by}{p.decided_by ? ` · decided by ${p.decided_by}` : ""}{p.rolled_back_by ? ` · rolled back by ${p.rolled_back_by}` : ""}</p>
          </li>
        ))}
      </ul>
      {act.isError && <p role="alert" className="text-xs text-bad">{act.error.message}</p>}
    </Card>
  );
}

// ---------------------------------------------------------------- one experiment
export function ExperimentView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const qc = useQueryClient();
  const exp = useQuery({
    queryKey: ["eval-experiment", id], queryFn: () => getJson<Experiment>(`/api/eval-experiments/${id}`),
    refetchInterval: (q) => (q.state.data && isActive(q.state.data.status) ? 2000 : false),
  });
  const stop = useMutation({ mutationFn: () => send(`/api/eval-experiments/${id}/stop`, "POST"), onSuccess: () => qc.invalidateQueries({ queryKey: ["eval-experiment", id] }) });
  const promote = useMutation({
    mutationFn: (configIndex: number) => send(`/api/eval-experiments/${id}/promotions`, "POST", { config_index: configIndex }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["eval-promotions"] }),
  });
  const [question, setQuestion] = useState(0);
  if (exp.isError) return <p role="alert" className="text-sm text-bad">{exp.error.message}</p>;
  if (!exp.data) return <p className="text-sm text-muted">Loading…</p>;
  const e = exp.data;
  const s = e.summary;
  const metrics = presentMetrics(s.configs);
  const best = bestPerMetric(s.configs);
  const sug = s.suggestion;
  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center gap-3">
        <FlaskConical aria-hidden="true" className="h-6 w-6 text-accent" />
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-2xl font-semibold tracking-tight">{e.name}</h1>
          <p className="text-sm text-muted">
            <Link className="text-accent underline" href={`/evaluation/datasets/${e.dataset_id}`}>{e.dataset_name}</Link> v{e.dataset_version} · {s.done} of {s.total} answers{e.judge_model ? ` · judge ${e.judge_model}` : ""}
          </p>
        </div>
        <ExperimentBadge status={e.status} />
        {isActive(e.status) && <Button variant="outline" disabled={stop.isPending} onClick={() => stop.mutate()}><CircleStop aria-hidden="true" className="h-4 w-4" /> Stop</Button>}
      </header>
      {isActive(e.status) && (
        <div role="progressbar" aria-label="Experiment progress" aria-valuemin={0} aria-valuemax={s.total} aria-valuenow={s.done} className="h-2 overflow-hidden rounded-full bg-glass-strong">
          <div className="h-full bg-accent transition-all" style={{ width: `${s.total ? (100 * s.done) / s.total : 0}%` }} />
        </div>
      )}
      {e.error && <p role="alert" className="text-sm text-bad">{e.error}</p>}
      {s.stopped_by_budget && <p role="status" className="text-sm text-warn">Stopped early: the {s.stopped_by_budget} budget was used up.</p>}
      {s.gate && (
        <Card className="space-y-1" role="region" aria-label="Gate verdict">
          <div className="flex items-center gap-2"><CardTitle className="text-sm">Gate</CardTitle><Verdict verdict={s.gate} /></div>
          {s.gate.failures.map((f) => <p key={f.metric} className="text-xs text-bad">{metricLabel(f.metric)} is {formatMetric(f.metric, f.value)}; the threshold is {formatMetric(f.metric, f.threshold)}.</p>)}
        </Card>
      )}

      <Card className="overflow-x-auto" tabIndex={0} role="region" aria-label="Results by configuration">
        <table className="w-full min-w-[32rem] text-sm">
          <caption className="mb-2 text-left text-sm font-semibold">Results by configuration</caption>
          <thead>
            <tr className="text-left text-xs text-muted">
              <th scope="col" className="py-1 pr-3">Metric</th>
              {s.configs.map((c) => (
                <th key={c.index} scope="col" className="py-1 pr-3">
                  <span className="block text-fg">{c.label}</span>
                  <span className="block font-normal">{describeConfig(e.configs[c.index] ?? {})}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {metrics.map((m) => (
              <tr key={m} className="border-t border-glass-border">
                <th scope="row" className="py-1 pr-3 text-left font-normal">{metricLabel(m)}</th>
                {s.configs.map((c) => (
                  <td key={c.index} className={cn("py-1 pr-3 tabular-nums", best[m] === c.index && "font-semibold text-ok")}>
                    {formatMetric(m, c.metrics[m])}{best[m] === c.index && <span className="sr-only"> (best)</span>}
                    <span className="ml-1 text-xs text-muted">n={c.counts[m]}</span>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {metrics.length === 0 && <p className="text-xs text-muted">No measurements yet.</p>}
      </Card>

      {s.comparisons.length > 0 && (
        <Card className="overflow-x-auto" tabIndex={0} role="region" aria-label="Comparisons with the baseline">
          <table className="w-full min-w-[32rem] text-sm">
            <caption className="mb-2 text-left text-sm font-semibold">Compared with the baseline (paired permutation test)</caption>
            <thead><tr className="text-left text-xs text-muted"><th scope="col">Configuration</th><th scope="col">Metric</th><th scope="col">Difference</th><th scope="col">Significance</th><th scope="col">Questions</th></tr></thead>
            <tbody>
              {s.comparisons.filter((c) => c.diff !== 0).map((c) => (
                <tr key={`${c.config_index}-${c.metric}`} className="border-t border-glass-border">
                  <td className="py-1 pr-3">{s.configs[c.config_index]?.label}</td>
                  <td className="py-1 pr-3">{metricLabel(c.metric)}</td>
                  <td className={cn("py-1 pr-3 tabular-nums", c.better === true && "text-ok", c.better === false && "text-bad")}>
                    {formatDiff(c.metric, c.diff)} {c.better === null ? "" : c.better ? "(better)" : "(worse)"}
                  </td>
                  <td className="py-1 pr-3">{formatP(c.p_value)}{c.significant && <Badge tone="accent" className="ml-1">significant</Badge>}</td>
                  <td className="py-1 pr-3 tabular-nums">{c.n}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {sug && e.status === "completed" && (
        <Card className="space-y-2" role="region" aria-label="Suggestion">
          <CardTitle className="text-sm">Suggestion</CardTitle>
          <p className="text-sm">{sug.reason}</p>
          {sug.promotable && (
            <div className="flex flex-wrap items-center gap-2">
              <Button disabled={promote.isPending || promote.isSuccess} onClick={() => promote.mutate(sug.config_index)}>Request promotion of {s.configs[sug.config_index]?.label}</Button>
              <span className="text-xs text-muted">Changes the knowledge base&apos;s retrieval strategy, k and minimum score only after approval.</span>
            </div>
          )}
          {promote.isSuccess && <p role="status" className="text-xs text-ok">Promotion requested. It waits for approval in the Evaluation Studio.</p>}
          {promote.isError && <p role="alert" className="text-xs text-bad">{promote.error.message}</p>}
        </Card>
      )}

      {e.cases.length > 0 && (
        <Card className="space-y-3" role="region" aria-label="Question details">
          <Field label="Question">
            <select className={fieldClass} value={question} onChange={(ev) => setQuestion(Number(ev.target.value))}>
              {e.cases.map((c, i) => <option key={i} value={i}>{i + 1}. {c.question}</option>)}
            </select>
          </Field>
          <QuestionDetail experiment={e} index={question} />
        </Card>
      )}
    </div>
  );
}

function QuestionDetail({ experiment: e, index }: { experiment: Experiment; index: number }) {
  const c = e.cases[index];
  if (!c) return null;
  return (
    <div className="space-y-3">
      <dl className="grid gap-1 text-xs sm:grid-cols-[10rem_1fr]">
        <dt className="text-muted">Expected answer</dt><dd>{c.expected_answer ?? "–"}</dd>
        <dt className="text-muted">Expected sources</dt><dd>{c.expected_sources.join(", ") || "–"}</dd>
        <dt className="text-muted">Evidence</dt><dd>{c.evidence.join(" · ") || "–"}</dd>
        <dt className="text-muted">Should decline</dt><dd>{c.should_refuse === null ? "not specified" : c.should_refuse ? "yes" : "no"}</dd>
      </dl>
      <div className="grid gap-3 lg:grid-cols-2">
        {e.summary.configs.map((cfg) => {
          const r = e.results.find((x) => x.config_index === cfg.index && x.case_index === index);
          return (
            <section key={cfg.index} aria-label={`${cfg.label} answer`} className="space-y-2 rounded-xl border border-glass-border p-3">
              <h3 className="text-sm font-semibold">{cfg.label}</h3>
              {!r && <p className="text-xs text-muted">Not answered yet.</p>}
              {r?.status === "error" && <p className="text-xs text-bad">{r.output.error}</p>}
              {r?.status === "ok" && (
                <>
                  <p className="whitespace-pre-wrap text-sm">{r.output.answer || "(empty answer)"}</p>
                  <p className="text-xs text-muted">{r.output.status === "insufficient_evidence" ? "Declined: not enough evidence" : "Answered"} · {formatMetric("latency_ms", r.latency_ms)}</p>
                  <ul className="flex flex-wrap gap-1" aria-label="Metrics">
                    {Object.entries(r.metrics).filter(([k]) => k !== "latency_ms").map(([k, v]) => <li key={k}><Badge>{metricLabel(k)} {formatMetric(k, v)}</Badge></li>)}
                  </ul>
                  {r.output.judge && <p className="text-xs"><span className="font-medium">Judge:</span> {r.output.judge.reason || r.output.judge.error}</p>}
                  {(r.output.retrieved ?? []).length > 0 && (
                    <ol className="space-y-1 text-xs" aria-label="Retrieved passages">
                      {(r.output.retrieved ?? []).map((p) => (
                        <li key={p.rank} className={cn("rounded-lg border p-2", p.relevant ? "border-ok/40" : "border-glass-border")}>
                          <span className="font-medium">{p.rank}. {p.title ?? "untitled"}</span>{" "}
                          {p.relevant ? <Badge tone="ok">relevant</Badge> : <Badge>not relevant</Badge>}
                          <p className="mt-1 text-muted">{p.excerpt}</p>
                        </li>
                      ))}
                    </ol>
                  )}
                </>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- one dataset
export function DatasetView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const qc = useQueryClient();
  const [version, setVersion] = useState<number | null>(null);
  const ds = useQuery({
    queryKey: ["eval-dataset", id, version],
    queryFn: () => getJson<Dataset>(version ? `/api/eval-datasets/${id}/versions/${version}` : `/api/eval-datasets/${id}`),
  });
  const [format, setFormat] = useState<"csv" | "json">("csv");
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const add = useMutation({
    mutationFn: async () => (await send(`/api/eval-datasets/${id}/versions`, "POST", { import: { format, text }, note: note.trim() || null })).json() as Promise<Dataset>,
    onSuccess: async (d) => { setText(""); setNote(""); setVersion(d.version?.version ?? null); await qc.invalidateQueries({ queryKey: ["eval-dataset", id] }); },
  });
  if (ds.isError) return <p role="alert" className="text-sm text-bad">{ds.error.message}</p>;
  if (!ds.data) return <p className="text-sm text-muted">Loading…</p>;
  const d = ds.data;
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">{d.name}</h1>
        <p className="mt-1 text-sm text-muted">Versions are immutable: experiments always record the exact questions they ran.</p>
      </header>
      <Card className="flex flex-wrap items-end gap-3">
        <Field label="Version">
          <select aria-label="Version" className={fieldClass} value={d.version?.version ?? ""} onChange={(e) => setVersion(Number(e.target.value))}>
            {d.versions.map((v) => <option key={v.id} value={v.version}>v{v.version} · {v.cases} questions{v.note ? ` · ${v.note}` : ""}</option>)}
          </select>
        </Field>
        <Link href="/evaluation" className="text-sm text-accent underline">Back to the Evaluation Studio</Link>
      </Card>
      <Card className="overflow-x-auto" tabIndex={0} role="region" aria-label="Questions">
        <table className="w-full min-w-[36rem] text-sm">
          <caption className="mb-2 text-left text-sm font-semibold">Questions in v{d.version?.version}</caption>
          <thead><tr className="text-left text-xs text-muted"><th scope="col">#</th><th scope="col">Question</th><th scope="col">Expected answer</th><th scope="col">Sources / evidence</th><th scope="col">Decline</th></tr></thead>
          <tbody>
            {(d.version?.cases ?? []).map((c, i) => (
              <tr key={i} className="border-t border-glass-border align-top">
                <td className="py-1 pr-2 tabular-nums">{i + 1}</td>
                <td className="py-1 pr-2">{c.question}</td>
                <td className="py-1 pr-2">{c.expected_answer ?? "–"}</td>
                <td className="py-1 pr-2 text-xs">{[...c.expected_sources, ...c.evidence].join(" · ") || "–"}</td>
                <td className="py-1 pr-2">{c.should_refuse === null ? "–" : c.should_refuse ? "yes" : "no"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <Card>
        <form className="space-y-2" aria-label="New version" onSubmit={(e) => { e.preventDefault(); if (text.trim()) add.mutate(); }}>
          <CardTitle className="text-sm">New version</CardTitle>
          <div className="grid gap-2 sm:grid-cols-2">
            <Field label="Format">
              <select className={fieldClass} value={format} onChange={(e) => setFormat(e.target.value as "csv" | "json")}><option value="csv">CSV</option><option value="json">JSON</option></select>
            </Field>
            <Field label="Note"><input className={fieldClass} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} placeholder="What changed" /></Field>
          </div>
          <Field label="All questions of the new version">
            <textarea className={cn(fieldClass, "h-28 font-mono text-xs")} value={text} onChange={(e) => setText(e.target.value)} placeholder={SAMPLE_CSV} spellCheck={false} />
          </Field>
          {add.isError && <p role="alert" className="text-xs text-bad">{add.error.message}</p>}
          <Button type="submit" disabled={!text.trim() || add.isPending}><Upload aria-hidden="true" className="h-4 w-4" /> Save version</Button>
        </form>
      </Card>
    </div>
  );
}
