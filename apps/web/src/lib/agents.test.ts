import { describe, expect, it } from "vitest";

import {
  type AgentRun, type AgentRunDetail, type AgentStep, applyEvent, budgetMeters, clampBudgets, DEFAULT_BUDGETS, describeStop,
  EMPTY_RUN, fromDetail, stepTitle,
} from "@/lib/agents";

const step = (n: number, extra: Partial<AgentStep> = {}): AgentStep => ({
  step: n, kind: "tool_call", note: null, tool: "search", input: { query: "refunds" }, observation: "[P1] x",
  status: "ok", passages: 1, duration_ms: 10, ...extra,
});

const run = (extra: Partial<AgentRun> = {}): AgentRun => ({
  id: "r1", knowledge_base_id: "kb", question: "q", model: "ollama/qwen3:8b", status: "succeeded", stop_reason: null,
  budgets: DEFAULT_BUDGETS, usage: { steps: 2, model_calls: 3, total_tokens: 1200, elapsed_ms: 4500, cost_usd: 0 },
  answer: "A [S1].", answer_status: "complete", citations: [], verification: null, created_at: "", finished_at: null, ...extra,
});

describe("applyEvent", () => {
  it("builds a run from streamed events", () => {
    let s = applyEvent(EMPTY_RUN, "run", { id: "r1" });
    s = applyEvent(s, "step", step(2) as unknown as Record<string, unknown>);
    s = applyEvent(s, "step", step(1) as unknown as Record<string, unknown>);
    expect(s.id).toBe("r1");
    expect(s.steps.map((x) => x.step)).toEqual([1, 2]);
    s = applyEvent(s, "approval", { id: "a1", step: 3, tool: "send_email", input: {} });
    s = applyEvent(s, "done", run({ status: "awaiting_approval" }) as unknown as Record<string, unknown>);
    expect(s.approval?.id).toBe("a1"); // still pending
    s = applyEvent(s, "answer", { answer: "A [S1].", status: "complete", citations: [], uncited: false, verification: null, used_web: false });
    expect(s.approval).toBeNull();
    s = applyEvent(s, "done", run() as unknown as Record<string, unknown>);
    expect(s.run?.status).toBe("succeeded");
    expect(applyEvent(s, "error", { message: "The model could not be reached." }).error).toBe("The model could not be reached.");
    expect(applyEvent(s, "unknown", {})).toBe(s);
  });

  it("replaces a re-sent step (a resumed run updates the step that waited for approval)", () => {
    let s = applyEvent(EMPTY_RUN, "step", step(1, { status: "awaiting_approval" }) as unknown as Record<string, unknown>);
    s = applyEvent(s, "step", step(1, { status: "denied" }) as unknown as Record<string, unknown>);
    expect(s.steps).toHaveLength(1);
    expect(s.steps[0].status).toBe("denied");
  });
});

describe("fromDetail", () => {
  it("restores a pending approval and the answer", () => {
    const detail: AgentRunDetail = {
      ...run({ status: "awaiting_approval", answer: null, answer_status: null }),
      steps: [step(1), step(2, { tool: "send_email", status: "awaiting_approval" })],
      approvals: [{ id: "a1", step_id: "s2", tool: "send_email", input: { to: "x" }, status: "pending", decided_by: null }],
    };
    const s = fromDetail(detail);
    expect(s.approval).toEqual({ id: "a1", step: 2, tool: "send_email", input: { to: "x" } });
    expect(s.answer).toBeNull();
    const done = fromDetail({ ...run({ answer_status: "insufficient_evidence" }), steps: [], approvals: [] });
    expect(done.answer?.status).toBe("insufficient_evidence");
    expect(done.approval).toBeNull();
  });
});

describe("display helpers", () => {
  it("describes stop reasons", () => {
    expect(describeStop("max_steps")).toBe("Step limit reached");
    expect(describeStop("loop_detected")).toBe("Stopped repeating the same call");
    expect(describeStop("model_error:timeout")).toBe("The model could not be reached");
    expect(describeStop(null)).toBeNull();
    expect(describeStop("other")).toBe("other");
  });

  it("computes budget meters", () => {
    const meters = budgetMeters(DEFAULT_BUDGETS, run().usage);
    expect(meters.map((m) => m.label)).toEqual(["Steps", "Model calls", "Tokens", "Time", "Cost"]);
    expect(meters[0]).toMatchObject({ used: 2, limit: 6, text: "2 / 6" });
    expect(meters[3].text).toBe("4.5 s / 120 s");
    expect(budgetMeters({ ...DEFAULT_BUDGETS, max_cost_usd: 0 }, {}).map((m) => m.label)).not.toContain("Cost");
    expect(budgetMeters({ ...DEFAULT_BUDGETS, max_steps: 1 }, { steps: 3 })[0].fraction).toBe(1);
  });

  it("titles steps", () => {
    expect(stepTitle(step(1))).toBe("search “refunds”");
    expect(stepTitle(step(1, { tool: "list_documents", input: {} }))).toBe("list_documents");
    expect(stepTitle(step(1, { kind: "answer" }))).toBe("Answer");
    expect(stepTitle(step(1, { kind: "stop" }))).toBe("Stopped");
    expect(stepTitle(step(1, { kind: "invalid_output", tool: null }))).toBe("Unreadable reply");
  });

  it("clamps budgets to the server caps", () => {
    expect(clampBudgets({ ...DEFAULT_BUDGETS, max_steps: 99, max_tokens: 10, max_seconds: Number.NaN })).toMatchObject({
      max_steps: 12, max_tokens: 1000, max_seconds: 120,
    });
  });
});
