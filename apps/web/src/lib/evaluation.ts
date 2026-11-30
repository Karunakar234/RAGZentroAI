/** Evaluation Studio (v0.17): API types and pure helpers. */

export type MetricName =
  | "recall_at_k" | "precision_at_k" | "mrr" | "ndcg_at_k" | "hit_rate"
  | "faithfulness" | "answer_relevance" | "answer_f1" | "citation_correctness" | "refusal_correct"
  | "latency_ms" | "tokens" | "cost_usd";

export const METRICS: { name: MetricName; label: string; group: "Retrieval" | "Answer" | "Cost" }[] = [
  { name: "recall_at_k", label: "Recall@K", group: "Retrieval" },
  { name: "precision_at_k", label: "Precision@K", group: "Retrieval" },
  { name: "mrr", label: "MRR", group: "Retrieval" },
  { name: "ndcg_at_k", label: "NDCG@K", group: "Retrieval" },
  { name: "hit_rate", label: "Hit rate", group: "Retrieval" },
  { name: "faithfulness", label: "Faithfulness", group: "Answer" },
  { name: "answer_relevance", label: "Answer relevance", group: "Answer" },
  { name: "answer_f1", label: "Answer F1", group: "Answer" },
  { name: "citation_correctness", label: "Citation correctness", group: "Answer" },
  { name: "refusal_correct", label: "Refusal correctness", group: "Answer" },
  { name: "latency_ms", label: "Latency", group: "Cost" },
  { name: "tokens", label: "Tokens", group: "Cost" },
  { name: "cost_usd", label: "Cost", group: "Cost" },
];
export const LOWER_IS_BETTER: ReadonlySet<MetricName> = new Set(["latency_ms", "tokens", "cost_usd"]);

export type Case = {
  question: string;
  expected_answer: string | null;
  expected_sources: string[];
  evidence: string[];
  should_refuse: boolean | null;
  tags: string[];
};

export type DatasetSummary = {
  id: string; name: string; description: string | null; knowledge_base_id: string | null;
  latest_version: number | null; cases: number | null; created_at: string; updated_at: string;
};
export type DatasetVersion = { id: string; version: number; cases: Case[]; note: string | null; created_by: string; created_at: string };
export type Dataset = DatasetSummary & {
  version: DatasetVersion | null;
  versions: { id: string; version: number; cases: number; note: string | null; created_by: string; created_at: string }[];
};

export type Config = {
  label?: string;
  kind?: "rag" | "workflow";
  knowledge_base_id?: string | null;
  strategy?: "vector" | "keyword" | "hybrid" | "hybrid_rerank" | "graph" | null;
  k?: number;
  min_score?: number;
  model?: string | null;
  prompt?: { id: string; version?: number | null } | null;
  corrective?: "off" | "auto";
  workflow_id?: string | null;
  workflow_version?: number | null;
};

export type ExperimentStatus = "queued" | "running" | "completed" | "failed" | "stopped";
export type ConfigSummary = {
  index: number; label: string; done: number; errors: number;
  metrics: Record<MetricName, number | null>; counts: Record<MetricName, number>;
};
export type Comparison = {
  config_index: number; metric: MetricName; n: number; baseline: number | null; candidate: number | null;
  diff: number | null; p_value: number | null; better: boolean | null; significant: boolean;
};
export type Suggestion = {
  config_index: number; metric: MetricName; value: number | null; significant: boolean; reason: string;
  promotable: boolean; settings: Record<string, unknown> | null;
};
export type GateVerdict = { passed: boolean; failures: { metric: MetricName; threshold: number; value: number | null }[]; thresholds: Record<string, number> };
export type Summary = {
  cases: number; total: number; done: number; configs: ConfigSummary[]; comparisons: Comparison[];
  suggestion: Suggestion | null; gate?: GateVerdict; partial?: boolean; stopped_by_budget?: string;
  used?: { model_calls: number; tokens: number; cost_usd: number };
};
export type RetrievedPassage = { rank: number; title: string | null; excerpt: string; score: number | null; relevant: boolean; matched: string[] };
export type Result = {
  config_index: number; case_index: number; status: "ok" | "error"; latency_ms: number;
  output: { answer?: string; status?: string; retrieved?: RetrievedPassage[]; citations?: (string | null)[];
    judge?: { faithfulness?: number; relevance?: number; reason?: string; error?: string } | null; error?: string };
  metrics: Partial<Record<MetricName, number>>;
};
export type ExperimentSummary = {
  id: string; name: string; status: ExperimentStatus; created_at: string; finished_at: string | null; gate_id: string | null;
  configs: number; dataset_id: string; dataset_version: number; dataset_name: string; summary: Summary | null;
};
export type Experiment = {
  id: string; name: string; status: ExperimentStatus; configs: Config[]; judge_model: string | null; error: string | null;
  dataset_id: string; dataset_version: number; dataset_name: string; created_at: string; finished_at: string | null;
  summary: Summary; results: Result[]; cases: Case[];
};
export type PromotionStatus = "pending" | "approved" | "denied" | "rolled_back";
export type Promotion = {
  id: string; knowledge_base_id: string; knowledge_base_name?: string; experiment_id: string | null; config_index: number;
  settings: Record<string, unknown>; previous: Record<string, unknown> | null; status: PromotionStatus; reason: string | null;
  requested_by: string; decided_by: string | null; decided_at: string | null; rolled_back_by: string | null; created_at: string;
};
export type Gate = {
  id: string; dataset_id: string; dataset_name?: string; name: string; config: Config; judge_model: string | null;
  thresholds: Record<string, number>; cron: string | null; next_run_at: string | null; enabled: boolean;
  last_experiment_id: string | null; last_status?: ExperimentStatus | null; last_verdict?: GateVerdict | null;
};

export const STATUS_TEXT: Record<ExperimentStatus, string> = {
  queued: "Queued", running: "Running", completed: "Completed", failed: "Failed", stopped: "Stopped",
};
export const PROMOTION_TEXT: Record<PromotionStatus, string> = {
  pending: "Waiting for approval", approved: "Approved", denied: "Denied", rolled_back: "Rolled back",
};

export function isActive(status: ExperimentStatus): boolean {
  return status === "queued" || status === "running";
}

export function metricLabel(name: string): string {
  return METRICS.find((m) => m.name === name)?.label ?? name;
}

/** Scores as 0.000, latency in ms or s, tokens as integers, cost in dollars; missing values as an en dash. */
export function formatMetric(name: string, value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  if (name === "latency_ms") return value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${Math.round(value)} ms`;
  if (name === "tokens") return Math.round(value).toLocaleString("en-US");
  if (name === "cost_usd") return `$${value.toFixed(4)}`;
  return value.toFixed(3);
}

/** A signed difference in the metric's own unit, e.g. "+0.120" or "−35 ms". */
export function formatDiff(name: string, diff: number | null): string {
  if (diff === null) return "–";
  const sign = diff > 0 ? "+" : diff < 0 ? "−" : "±";
  return sign + formatMetric(name, Math.abs(diff));
}

export function formatP(p: number | null): string {
  if (p === null) return "–";
  return p < 0.001 ? "p < 0.001" : `p = ${p.toFixed(3)}`;
}

/** The best configuration index per metric (ties: the lowest index), taking direction into account. */
export function bestPerMetric(configs: ConfigSummary[]): Partial<Record<MetricName, number>> {
  const out: Partial<Record<MetricName, number>> = {};
  for (const { name } of METRICS) {
    let best: number | undefined;
    let bestValue: number | null = null;
    for (const c of configs) {
      const v = c.metrics[name];
      if (v === null || v === undefined) continue;
      const better = bestValue === null || (LOWER_IS_BETTER.has(name) ? v < bestValue : v > bestValue);
      if (better) { best = c.index; bestValue = v; }
    }
    if (best !== undefined && configs.length > 1) out[name] = best;
  }
  return out;
}

/** Metrics that have at least one value in any configuration (to hide empty rows). */
export function presentMetrics(configs: ConfigSummary[]): MetricName[] {
  return METRICS.map((m) => m.name).filter((name) => configs.some((c) => (c.counts?.[name] ?? 0) > 0));
}

export function describeConfig(c: Config): string {
  if (c.kind === "workflow") return `Workflow v${c.workflow_version ?? "?"}`;
  const parts = [c.strategy ?? "default strategy", `k=${c.k ?? 5}`, `min ${c.min_score ?? 0.25}`];
  if (c.model) parts.push(c.model);
  if (c.prompt) parts.push(`prompt${c.prompt.version ? ` v${c.prompt.version}` : ""}`);
  return parts.join(" · ");
}

/** Parse "metric >= value" lines into gate thresholds; returns the thresholds or a message for the first bad line. */
export function parseThresholds(text: string): { thresholds: Record<string, number> } | { error: string } {
  const thresholds: Record<string, number> = {};
  const names = new Set<string>(METRICS.map((m) => m.name));
  for (const raw of text.split(/\n|,/)) {
    const line = raw.trim();
    if (!line) continue;
    const m = /^([a-z_@]+)\s*(?:>=|<=|=|:)?\s*([0-9.]+)$/i.exec(line);
    if (!m) return { error: `Cannot read “${line}”. Use lines like “hit_rate >= 0.8”.` };
    const name = m[1].toLowerCase();
    if (!names.has(name)) return { error: `Unknown metric “${name}”.` };
    const value = Number(m[2]);
    if (!Number.isFinite(value)) return { error: `“${m[2]}” is not a number.` };
    thresholds[name] = value;
  }
  if (Object.keys(thresholds).length === 0) return { error: "Add at least one threshold." };
  return { thresholds };
}
