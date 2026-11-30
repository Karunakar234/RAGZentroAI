import { describe, expect, it } from "vitest";

import { DEFAULT_BUDGETS } from "@/lib/agents";
import {
  type AgentCitation, applyOrchEvent, citationAgent, clampShared, DEFAULT_SHARED, EMPTY_ORCH, fromTree, type Orchestration,
  type OrchestrationTree, planErrors,
} from "@/lib/orchestrations";

const orch = (extra: Partial<Orchestration> = {}): Orchestration => ({
  id: "o1", knowledge_base_id: "kb", task: "Compare", model: "ollama/qwen3:8b", status: "running", stop_reason: null,
  plan: [], budgets: DEFAULT_SHARED, agent_budgets: DEFAULT_BUDGETS, usage: {}, answer: null, answer_status: null,
  citations: [], verification: null, created_at: "", finished_at: null, ...extra,
});
const ev = (o: unknown) => o as Record<string, unknown>;
const step = (n: number, agent: Record<string, unknown>) => ev({
  step: n, kind: "tool_call", note: null, tool: "search", input: { query: "x" }, observation: "[P1]", status: "ok",
  passages: 1, duration_ms: 1, agent,
});

describe("applyOrchEvent", () => {
  it("builds the agent tree from streamed events", () => {
    let s = applyOrchEvent(EMPTY_ORCH, "orchestration", ev(orch()));
    s = applyOrchEvent(s, "plan", { steps: [{ role: "researcher", task: "A?" }, { role: "analyst", task: "B?" }] });
    s = applyOrchEvent(s, "agent", { step_index: 1, role: "analyst", task: "B?", run_id: "r2", status: "running" });
    s = applyOrchEvent(s, "agent", { step_index: 0, role: "researcher", task: "A?", run_id: "r1", status: "running" });
    s = applyOrchEvent(s, "step", step(2, { step_index: 0, role: "researcher", run_id: "r1" }));
    s = applyOrchEvent(s, "step", step(1, { step_index: 0, role: "researcher", run_id: "r1" }));
    s = applyOrchEvent(s, "agent_done", { step_index: 0, role: "researcher", run_id: "r1", status: "succeeded", stop_reason: null, usage: { steps: 2 } });
    expect(s.id).toBe("o1");
    expect(s.agents.map((a) => a.role)).toEqual(["researcher", "analyst"]);
    expect(s.agents[0].steps.map((x) => x.step)).toEqual([1, 2]);
    expect(s.agents[0].status).toBe("succeeded");
    s = applyOrchEvent(s, "approval", { id: "a1", step: 1, tool: "mcp_x", input: {}, agent: { step_index: 1, role: "operator" } });
    s = applyOrchEvent(s, "done", ev(orch({ status: "awaiting_approval" })));
    expect(s.approval?.id).toBe("a1");
    expect(s.plan).toHaveLength(2); // a done event without a plan keeps the streamed one
    s = applyOrchEvent(s, "verifier", { sent_back: ["Claim."] });
    s = applyOrchEvent(s, "answer", { content: "A [S1].", status: "complete", citations: [], verification: null });
    expect(s.approval).toBeNull();
    expect(s.sentBack).toEqual(["Claim."]);
    expect(applyOrchEvent(s, "error", { message: "boom" }).error).toBe("boom");
    expect(applyOrchEvent(s, "unknown", {})).toBe(s);
  });

  it("shows steps even when the agent event was missed", () => {
    const s = applyOrchEvent({ ...EMPTY_ORCH, plan: [{ role: "researcher", task: "A?" }] }, "step", step(1, { step_index: 0, role: "researcher", run_id: "r1" }));
    expect(s.agents[0]).toMatchObject({ key: "r1", task: "A?", status: "running" });
  });
});

describe("fromTree", () => {
  it("restores agents, a pending approval and the answer", () => {
    const tree = {
      ...orch({ status: "awaiting_approval", plan: [{ role: "operator", task: "Send" }], answer: "A", answer_status: "complete",
        verification: { method: "lexical", supported: 1, unsupported: 0, claims: [], sent_back: ["x"] } as unknown as Orchestration["verification"] }),
      agents: [{
        id: "r1", knowledge_base_id: "kb", question: "Send", model: "m", status: "awaiting_approval", stop_reason: null, budgets: DEFAULT_BUDGETS,
        usage: {}, answer: null, answer_status: null, citations: [], verification: null, created_at: "", finished_at: null,
        role: "operator", step_index: 0, pending_approval: { id: "a1", tool: "mcp_send", input: { to: "x" } },
        steps: [{ ...(step(1, {}) as object), status: "awaiting_approval" }],
      }],
    } as unknown as OrchestrationTree;
    const s = fromTree(tree);
    expect(s.approval).toMatchObject({ id: "a1", step: 1, agent: { role: "operator", run_id: "r1" } });
    expect(s.agents[0].task).toBe("Send");
    expect(s.answer?.content).toBe("A");
    expect(s.sentBack).toEqual(["x"]);
  });
});

describe("helpers", () => {
  it("names the agent behind a citation", () => {
    const c = (agent: AgentCitation["agent"]) => ({ agent }) as AgentCitation;
    expect(citationAgent(c({ role: "researcher", step_index: 1 }))).toBe("Researcher (step 2)");
    expect(citationAgent(c({ role: "verifier", step_index: 3 }))).toBe("Verifier");
    expect(citationAgent(c({}))).toBeNull();
  });

  it("validates an edited plan", () => {
    expect(planErrors([{ role: "researcher", task: "Refund window?" }])).toEqual([]);
    expect(planErrors([])).toHaveLength(1);
    expect(planErrors([{ role: "researcher", task: "x" }])[0]).toMatch(/Step 1/);
    expect(planErrors(Array(5).fill({ role: "researcher", task: "abc" }))).toHaveLength(1);
  });

  it("clamps shared budgets to the server caps", () => {
    const b = clampShared({ ...DEFAULT_SHARED, max_steps: 999, max_model_calls: Number.NaN, max_seconds: 1 });
    expect(b).toMatchObject({ max_steps: 48, max_model_calls: 24, max_seconds: 10 });
  });
});
