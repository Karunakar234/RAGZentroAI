/** Agent runs (v0.8): types, the live-event reducer and display helpers. Pure, so it is unit-tested. */

import type { Citation, Verification } from "@/lib/rag";

export interface Budgets {
  max_steps: number;
  max_model_calls: number;
  max_tokens: number;
  max_cost_usd: number;
  max_seconds: number;
}

export const DEFAULT_BUDGETS: Budgets = { max_steps: 6, max_model_calls: 10, max_tokens: 40_000, max_cost_usd: 0.05, max_seconds: 120 };
/** Server-side caps (the ai-engine rejects anything above them). */
export const BUDGET_LIMITS: Record<keyof Budgets, { min: number; max: number }> = {
  max_steps: { min: 1, max: 12 },
  max_model_calls: { min: 2, max: 24 },
  max_tokens: { min: 1_000, max: 200_000 },
  max_cost_usd: { min: 0, max: 5 },
  max_seconds: { min: 5, max: 600 },
};

export interface RunUsage {
  steps: number;
  model_calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  elapsed_ms: number;
  estimated?: boolean;
}

export type RunStatus = "running" | "awaiting_approval" | "succeeded" | "stopped" | "failed";
export type StepKind = "tool_call" | "answer" | "invalid_output" | "refused" | "stop";
export type StepStatus = "ok" | "error" | "refused" | "awaiting_approval" | "denied";

export interface AgentStep {
  step: number;
  kind: StepKind;
  note: string | null;
  tool: string | null;
  input: Record<string, unknown> | null;
  observation: string | null;
  status: StepStatus;
  passages: number;
  duration_ms: number;
}

export interface Approval {
  id: string;
  step: number;
  tool: string;
  input: Record<string, unknown> | null;
}

export interface AgentAnswer {
  answer: string;
  status: "complete" | "insufficient_evidence";
  citations: Citation[];
  uncited: boolean;
  verification: Verification | null;
  used_web: boolean;
}

export interface AgentRun {
  id: string;
  knowledge_base_id: string;
  question: string;
  model: string;
  status: RunStatus;
  stop_reason: string | null;
  budgets: Budgets;
  usage: Partial<RunUsage>;
  answer: string | null;
  answer_status: AgentAnswer["status"] | null;
  citations: Citation[];
  verification: Verification | null;
  created_at: string;
  finished_at: string | null;
}

export interface StoredApproval {
  id: string;
  step_id: string;
  tool: string;
  input: Record<string, unknown>;
  status: "pending" | "approved" | "denied";
  decided_by: string | null;
}

export interface AgentRunDetail extends AgentRun {
  steps: AgentStep[];
  approvals: StoredApproval[];
}

export interface RunSummary {
  id: string;
  knowledge_base_id: string;
  question: string;
  model: string;
  status: RunStatus;
  stop_reason: string | null;
  usage: Partial<RunUsage>;
  created_at: string;
}

/** What the page shows for one run, built from streamed events or a stored run. */
export interface LiveRun {
  id: string | null;
  steps: AgentStep[];
  approval: Approval | null;
  answer: AgentAnswer | null;
  run: AgentRun | null;
  error: string | null;
}

export const EMPTY_RUN: LiveRun = { id: null, steps: [], approval: null, answer: null, run: null, error: null };

/** Apply one server event. Steps are keyed by number, so a resumed run's re-sent step replaces the old one. */
export function applyEvent(state: LiveRun, event: string, data: Record<string, unknown>): LiveRun {
  switch (event) {
    case "run":
      return { ...state, id: String(data.id) };
    case "step": {
      const step = data as unknown as AgentStep;
      const steps = state.steps.filter((s) => s.step !== step.step);
      return { ...state, steps: [...steps, step].sort((a, b) => a.step - b.step) };
    }
    case "approval":
      return { ...state, approval: data as unknown as Approval };
    case "answer":
      return { ...state, answer: data as unknown as AgentAnswer, approval: null };
    case "done": {
      const run = data as unknown as AgentRun;
      return { ...state, id: run.id, run, approval: run.status === "awaiting_approval" ? state.approval : null };
    }
    case "error":
      return { ...state, error: String(data.message ?? "The run failed.") };
    default:
      return state;
  }
}

/** A stored run as page state (history view). */
export function fromDetail(d: AgentRunDetail): LiveRun {
  const pending = d.approvals.find((a) => a.status === "pending");
  const pendingStep = pending ? d.steps.find((s) => s.status === "awaiting_approval") : undefined;
  return {
    id: d.id,
    steps: d.steps,
    approval: pending && pendingStep ? { id: pending.id, step: pendingStep.step, tool: pending.tool, input: pending.input } : null,
    answer: d.answer === null ? null : {
      answer: d.answer,
      status: d.answer_status ?? "complete",
      citations: d.citations, uncited: false, verification: d.verification, used_web: d.citations.some((c) => c.kind === "web"),
    },
    run: d,
    error: null,
  };
}

const STOP_TEXT: Record<string, string> = {
  max_steps: "Step limit reached",
  max_model_calls: "Model-call limit reached",
  max_tokens: "Token limit reached",
  max_cost_usd: "Cost limit reached",
  max_seconds: "Time limit reached",
  loop_detected: "Stopped repeating the same call",
  invalid_output: "The model's replies could not be understood",
};

export function describeStop(reason: string | null | undefined): string | null {
  if (!reason) return null;
  if (reason.startsWith("model_error")) return "The model could not be reached";
  return STOP_TEXT[reason] ?? reason;
}

export const STATUS_TEXT: Record<RunStatus, string> = {
  running: "Running",
  awaiting_approval: "Waiting for your approval",
  succeeded: "Finished",
  stopped: "Stopped by a budget",
  failed: "Failed",
};

export interface Meter {
  label: string;
  used: number;
  limit: number;
  /** 0..1 */
  fraction: number;
  text: string;
}

/** Budget meters (used vs limit). The cost meter is omitted when nothing was charged and no budget is set. */
export function budgetMeters(budgets: Budgets, usage: Partial<RunUsage>): Meter[] {
  const m = (label: string, used: number, limit: number, text: string): Meter =>
    ({ label, used, limit, fraction: limit > 0 ? Math.min(1, used / limit) : 0, text });
  const meters = [
    m("Steps", usage.steps ?? 0, budgets.max_steps, `${usage.steps ?? 0} / ${budgets.max_steps}`),
    m("Model calls", usage.model_calls ?? 0, budgets.max_model_calls, `${usage.model_calls ?? 0} / ${budgets.max_model_calls}`),
    m("Tokens", usage.total_tokens ?? 0, budgets.max_tokens,
      `${(usage.total_tokens ?? 0).toLocaleString("en-US")} / ${budgets.max_tokens.toLocaleString("en-US")}${usage.estimated ? " (estimated)" : ""}`),
    m("Time", (usage.elapsed_ms ?? 0) / 1000, budgets.max_seconds, `${((usage.elapsed_ms ?? 0) / 1000).toFixed(1)} s / ${budgets.max_seconds} s`),
  ];
  if ((usage.cost_usd ?? 0) > 0 || budgets.max_cost_usd > 0) {
    meters.push(m("Cost", usage.cost_usd ?? 0, budgets.max_cost_usd, `$${(usage.cost_usd ?? 0).toFixed(4)} / $${budgets.max_cost_usd.toFixed(2)}`));
  }
  return meters;
}

/** One line describing a step, e.g. `search "refund window"`. */
export function stepTitle(s: AgentStep): string {
  if (s.kind === "answer") return "Answer";
  if (s.kind === "stop") return "Stopped";
  if (s.kind === "invalid_output" && !s.tool) return "Unreadable reply";
  const arg = s.input && typeof s.input.query === "string" ? ` “${s.input.query}”` : "";
  return `${s.tool ?? "?"}${arg}`;
}

export function clampBudgets(b: Budgets): Budgets {
  const out = { ...b };
  for (const key of Object.keys(BUDGET_LIMITS) as (keyof Budgets)[]) {
    const { min, max } = BUDGET_LIMITS[key];
    const v = Number.isFinite(out[key]) ? out[key] : DEFAULT_BUDGETS[key];
    out[key] = Math.min(max, Math.max(min, v));
  }
  return out;
}
