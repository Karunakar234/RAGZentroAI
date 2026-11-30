/** Multi-agent orchestration (v0.14): types, the live-event reducer and display helpers. Pure, so it is unit-tested. */

import type { AgentRun, AgentStep, Budgets, RunUsage } from "@/lib/agents";
import type { Citation, Verification } from "@/lib/rag";

export type Role = "researcher" | "analyst" | "operator" | "verifier";
export type OrchestrationStatus = "planning" | "awaiting_plan" | "running" | "awaiting_approval" | "succeeded" | "stopped" | "failed";

export interface PlanStep { role: Exclude<Role, "verifier">; task: string }

export type SharedBudgets = Budgets;

export const DEFAULT_SHARED: SharedBudgets = { max_steps: 16, max_model_calls: 24, max_tokens: 120_000, max_cost_usd: 0.15, max_seconds: 300 };
export const SHARED_LIMITS: Record<keyof SharedBudgets, { min: number; max: number }> = {
  max_steps: { min: 1, max: 48 },
  max_model_calls: { min: 3, max: 80 },
  max_tokens: { min: 2_000, max: 600_000 },
  max_cost_usd: { min: 0, max: 10 },
  max_seconds: { min: 10, max: 1800 },
};
export const MAX_PLAN_STEPS = 4;

export interface AgentTag { step_index: number; role: Role; run_id?: string }
export interface AgentCitation extends Citation { agent: Partial<AgentTag> }

export interface Orchestration {
  id: string;
  knowledge_base_id: string;
  task: string;
  model: string;
  status: OrchestrationStatus;
  stop_reason: string | null;
  plan: PlanStep[];
  budgets: SharedBudgets;
  agent_budgets: Budgets;
  usage: Partial<RunUsage> & { supervisor?: Partial<RunUsage> };
  answer: string | null;
  answer_status: "complete" | "insufficient_evidence" | null;
  citations: AgentCitation[];
  verification: (Verification & { sent_back?: string[] }) | null;
  created_at: string;
  finished_at: string | null;
}

export interface TreeAgent extends AgentRun { role: Role; step_index: number; steps: AgentStep[]; pending_approval: { id: string; tool: string; input: Record<string, unknown> } | null }
export interface OrchestrationTree extends Orchestration { agents: TreeAgent[] }

export interface AgentNode {
  key: string;
  step_index: number;
  role: Role;
  task: string;
  run_id: string | null;
  status: string;
  stop_reason: string | null;
  steps: AgentStep[];
  usage: Partial<RunUsage>;
}

export interface OrchApproval { id: string; step: number; tool: string; input: Record<string, unknown> | null; agent: AgentTag }
export interface OrchAnswer { content: string; status: "complete" | "insufficient_evidence"; citations: AgentCitation[]; verification: Orchestration["verification"] }

export interface LiveOrchestration {
  id: string | null;
  plan: PlanStep[];
  agents: AgentNode[];
  approval: OrchApproval | null;
  sentBack: string[];
  answer: OrchAnswer | null;
  orch: Orchestration | null;
  error: string | null;
}

export const EMPTY_ORCH: LiveOrchestration = { id: null, plan: [], agents: [], approval: null, sentBack: [], answer: null, orch: null, error: null };

const nodeKey = (t: { step_index: number; run_id?: string | null }) => t.run_id ?? `step-${t.step_index}`;

function upsert(agents: AgentNode[], node: AgentNode): AgentNode[] {
  const rest = agents.filter((a) => a.key !== node.key);
  return [...rest, node].sort((a, b) => a.step_index - b.step_index);
}

/** Apply one server event to the page state. */
export function applyOrchEvent(state: LiveOrchestration, event: string, data: Record<string, unknown>): LiveOrchestration {
  switch (event) {
    case "orchestration":
    case "done": {
      const orch = data as unknown as Orchestration;
      return { ...state, id: orch.id, orch, plan: orch.plan?.length ? orch.plan : state.plan,
        approval: orch.status === "awaiting_approval" ? state.approval : null };
    }
    case "plan":
      return { ...state, plan: (data.steps as PlanStep[]) ?? [] };
    case "agent": {
      const tag = data as unknown as AgentTag & { task: string; status: string };
      return { ...state, agents: upsert(state.agents, {
        key: nodeKey(tag), step_index: tag.step_index, role: tag.role, task: tag.task, run_id: tag.run_id ?? null,
        status: tag.status, stop_reason: null, steps: [], usage: {},
      }) };
    }
    case "step": {
      const step = data as unknown as AgentStep & { agent: AgentTag };
      const key = nodeKey(step.agent);
      const node = state.agents.find((a) => a.key === key) ?? {
        key, step_index: step.agent.step_index, role: step.agent.role, task: state.plan[step.agent.step_index]?.task ?? "",
        run_id: step.agent.run_id ?? null, status: "running", stop_reason: null, steps: [], usage: {},
      };
      const steps = [...node.steps.filter((s) => s.step !== step.step), step].sort((a, b) => a.step - b.step);
      return { ...state, agents: upsert(state.agents, { ...node, steps }) };
    }
    case "agent_done": {
      const d = data as unknown as AgentTag & { status: string; stop_reason: string | null; usage: Partial<RunUsage> };
      const node = state.agents.find((a) => a.key === nodeKey(d));
      return node ? { ...state, agents: upsert(state.agents, { ...node, status: d.status, stop_reason: d.stop_reason, usage: d.usage ?? {} }) } : state;
    }
    case "approval":
      return { ...state, approval: data as unknown as OrchApproval };
    case "verifier":
      return { ...state, sentBack: (data.sent_back as string[]) ?? [] };
    case "answer":
      return { ...state, answer: data as unknown as OrchAnswer, approval: null };
    case "error":
      return { ...state, error: String(data.message ?? "The run failed.") };
    default:
      return state;
  }
}

/** A stored orchestration (execution history) as page state. */
export function fromTree(t: OrchestrationTree): LiveOrchestration {
  const agents: AgentNode[] = t.agents.map((a) => ({
    key: a.id, step_index: a.step_index, role: a.role, task: a.question, run_id: a.id, status: a.status,
    stop_reason: a.stop_reason, steps: a.steps, usage: a.usage,
  }));
  const paused = t.agents.find((a) => a.pending_approval);
  const pendingStep = paused?.steps.find((s) => s.status === "awaiting_approval");
  return {
    id: t.id, plan: t.plan, agents,
    approval: paused?.pending_approval && pendingStep ? {
      ...paused.pending_approval, step: pendingStep.step, agent: { step_index: paused.step_index, role: paused.role, run_id: paused.id },
    } : null,
    sentBack: t.verification?.sent_back ?? [],
    answer: t.answer === null ? null : { content: t.answer, status: t.answer_status ?? "complete", citations: t.citations, verification: t.verification },
    orch: t,
    error: null,
  };
}

export const ROLE_TEXT: Record<Role, string> = {
  researcher: "Researcher",
  analyst: "Data analyst",
  operator: "Tool operator",
  verifier: "Verifier",
};

export const ROLE_HELP: Record<Role, string> = {
  researcher: "searches and reads documents",
  analyst: "queries uploaded tables",
  operator: "uses MCP tools (side effects need approval)",
  verifier: "looks for evidence behind unsupported claims",
};

export const ORCH_STATUS_TEXT: Record<OrchestrationStatus, string> = {
  planning: "Planning",
  awaiting_plan: "Waiting for you to approve the plan",
  running: "Running",
  awaiting_approval: "Waiting for your approval",
  succeeded: "Finished",
  stopped: "Stopped",
  failed: "Failed",
};

/** Who produced a citation, e.g. "Researcher (step 2)". */
export function citationAgent(c: AgentCitation): string | null {
  const role = c.agent?.role;
  if (!role) return null;
  return role === "verifier" ? ROLE_TEXT.verifier : `${ROLE_TEXT[role]} (step ${(c.agent.step_index ?? 0) + 1})`;
}

/** Validate a plan edited in the browser before sending it (the server validates again). */
export function planErrors(plan: PlanStep[]): string[] {
  const errors: string[] = [];
  if (plan.length < 1 || plan.length > MAX_PLAN_STEPS) errors.push(`A plan has 1 to ${MAX_PLAN_STEPS} steps.`);
  plan.forEach((s, i) => {
    const t = s.task.trim();
    if (t.length < 3 || t.length > 600) errors.push(`Step ${i + 1}: the task must be 3 to 600 characters.`);
  });
  return errors;
}

export function clampShared(b: SharedBudgets): SharedBudgets {
  const out = { ...b };
  for (const key of Object.keys(SHARED_LIMITS) as (keyof SharedBudgets)[]) {
    const { min, max } = SHARED_LIMITS[key];
    const v = Number.isFinite(out[key]) ? out[key] : DEFAULT_SHARED[key];
    out[key] = Math.min(max, Math.max(min, v));
  }
  return out;
}
