import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const OID = "8d2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const R1 = "9e2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const R2 = "ae2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const APPROVAL = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";

const KB = {
  id: KB_ID, name: "Store policies", description: null, embedding_model: "ollama/all-minilm", embedding_dimensions: 384,
  chunk_size: 1000, chunk_overlap: 150, document_count: 1, chunk_count: 2, text_search_config: "english",
  retrieval_strategy: "hybrid", vector_weight: 1, keyword_weight: 1, rerank_model: null, rerank_method: "llm", created_at: "2026-11-28T00:00:00Z", updated_at: "2026-11-28T00:00:00Z",
};
const MODELS = {
  data: [{ id: "ollama/qwen3:8b", provider: "ollama", name: "qwen3:8b", local: true, context_length: 40960,
    capabilities: { chat: true, streaming: true, embeddings: false, tools: true, vision: false, thinking: false } }],
  providers: [{ name: "ollama", status: "up", error: null, model_count: 1 }],
};
const SHARED = { max_steps: 16, max_model_calls: 24, max_tokens: 120000, max_cost_usd: 0.15, max_seconds: 300 };
const AGENT = { max_steps: 6, max_model_calls: 10, max_tokens: 40000, max_cost_usd: 0.05, max_seconds: 120 };
const PLAN = [
  { role: "researcher", task: "What is the refund window?" },
  { role: "operator", task: "Tell the team about the refund window" },
];
const CITATION = {
  source: "S1", chunk_id: "c1", document_id: "d1", document_version: 1, title: "policies.md", chunk_index: 0, page: null,
  headings: ["Store policies", "Refunds"], excerpt: "Refund requests must be submitted within thirty days.", score: 0.7, cited: true,
  kind: "document", url: null, agent: { step_index: 0, role: "researcher", run_id: R1 },
};
const orch = (extra: Record<string, unknown> = {}) => ({
  id: OID, knowledge_base_id: KB_ID, task: "Refund window, and tell the team", model: "ollama/qwen3:8b", status: "running",
  stop_reason: null, plan: PLAN, budgets: SHARED, agent_budgets: AGENT,
  usage: { steps: 2, model_calls: 5, total_tokens: 2000, cost_usd: 0, elapsed_ms: 6000 },
  answer: null, answer_status: null, citations: [], verification: null, created_at: "2026-11-30T00:00:00Z", finished_at: null, ...extra,
});
const step = (n: number, agent: Record<string, unknown>, extra: Record<string, unknown> = {}) => ({
  step: n, kind: "tool_call", note: "looking", tool: "search", input: { query: "refund window" },
  observation: "[P1] policies.md > Refunds: thirty days.", status: "ok", passages: 1, duration_ms: 500, agent, ...extra,
});
const A1 = { step_index: 0, role: "researcher", run_id: R1 };
const A2 = { step_index: 1, role: "operator", run_id: R2 };
const ANSWER = {
  content: "Refunds must be requested within thirty days [S1].", status: "complete", citations: [CITATION],
  verification: { method: "lexical", checked: 1, supported: 1, unsupported: [], sent_back: [] },
};

function sse(events: [string, unknown][]): string {
  return events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
}

async function mockApi(page: Page) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.14.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/models", (r) => r.fulfill({ json: MODELS }));
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [KB] } }));
}

test("plan review, a paused side effect and an answer with the agent behind each citation", async ({ page }) => {
  await mockApi(page);
  const sent: unknown[] = [];
  await page.route(`**/api/knowledge-bases/${KB_ID}/orchestrations`, (r) => {
    sent.push(r.request().postDataJSON());
    return r.fulfill({ headers: { "Content-Type": "text/event-stream" }, body: sse([
      ["orchestration", orch({ status: "planning", plan: [] })],
      ["plan", { steps: PLAN }],
      ["done", orch({ status: "awaiting_plan" })],
    ]) });
  });
  await page.route(`**/api/orchestrations/${OID}/plan`, (r) => {
    sent.push(r.request().postDataJSON());
    return r.fulfill({ headers: { "Content-Type": "text/event-stream" }, body: sse([
      ["plan", { steps: PLAN }],
      ["agent", { ...A1, task: PLAN[0].task, status: "running", budgets: AGENT }],
      ["step", step(1, A1)],
      ["agent_done", { ...A1, status: "succeeded", stop_reason: null, usage: { steps: 1 } }],
      ["agent", { ...A2, task: PLAN[1].task, status: "running", budgets: AGENT }],
      ["step", step(1, A2, { tool: "mcp_send_note", input: { text: "30 days" }, status: "awaiting_approval", passages: 0 })],
      ["approval", { id: APPROVAL, step: 1, tool: "mcp_send_note", input: { text: "30 days" }, agent: A2 }],
      ["done", orch({ status: "awaiting_approval" })],
    ]) });
  });
  await page.route(`**/api/orchestrations/${OID}/approvals/${APPROVAL}`, (r) => {
    sent.push(r.request().postDataJSON());
    return r.fulfill({ headers: { "Content-Type": "text/event-stream" }, body: sse([
      ["step", step(1, A2, { tool: "mcp_send_note", input: { text: "30 days" }, observation: "Note sent.", passages: 0 })],
      ["agent_done", { ...A2, status: "succeeded", stop_reason: null, usage: { steps: 1 } }],
      ["answer", ANSWER],
      ["done", orch({ status: "succeeded", answer: ANSWER.content, answer_status: "complete", citations: [CITATION] })],
    ]) });
  });

  await page.goto("/multi-agent");
  await page.getByLabel("Task for the team").fill("Refund window, and tell the team");
  await page.getByRole("button", { name: "Plan" }).click();
  const review = page.getByRole("region", { name: "Review the plan" });
  await expect(review).toBeVisible();
  await review.getByLabel("Step 1 task").fill("What is the refund request deadline?");
  await review.getByRole("button", { name: "Add step" }).click();
  await expect(review.getByText("Step 3: the task must be 3 to 600 characters.")).toBeVisible();
  await review.getByRole("button", { name: "Remove step 3" }).click();
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
  await review.getByRole("button", { name: "Run plan" }).click();

  const approval = page.getByRole("region", { name: "Approval needed" });
  await expect(approval).toContainText("Tool operator wants to run “mcp_send_note”");
  await expect(page.getByRole("list", { name: "Researcher steps" })).toBeVisible();
  await approval.getByRole("button", { name: "Approve" }).click();
  const answer = page.getByRole("region", { name: "Team answer" });
  await expect(answer).toContainText("thirty days");
  await expect(answer).toContainText("found by Researcher (step 1)");
  await expect(page.getByRole("heading", { name: "Finished" }).or(page.getByText("Finished", { exact: true })).first()).toBeVisible();

  expect(sent[0]).toMatchObject({ task: "Refund window, and tell the team", review_plan: true, budgets: SHARED, agent_budgets: AGENT });
  expect(sent[1]).toEqual({ steps: [{ role: "researcher", task: "What is the refund request deadline?" }, PLAN[1]], stream: true });
  expect(sent[2]).toEqual({ approve: true, stream: true });
});

test("execution history opens a run as its agent tree", async ({ page }) => {
  await mockApi(page);
  const done = orch({ status: "succeeded", answer: ANSWER.content, answer_status: "complete", citations: [CITATION] });
  await page.route("**/api/orchestrations", (r) => r.fulfill({ json: { data: [done] } }));
  await page.route(`**/api/orchestrations/${OID}`, (r) => r.fulfill({ json: { ...done, agents: [{
    id: R1, knowledge_base_id: KB_ID, question: PLAN[0].task, model: "ollama/qwen3:8b", status: "succeeded", stop_reason: null,
    budgets: AGENT, usage: { steps: 1 }, answer: null, answer_status: null, citations: [], verification: null,
    created_at: "2026-11-30T00:00:00Z", finished_at: null, role: "researcher", step_index: 0, pending_approval: null,
    steps: [step(1, A1)],
  }] } }));
  await page.goto("/executions");
  await page.getByRole("button", { name: /^Refund window, and tell the team Finished/ }).click();
  await expect(page.getByRole("list", { name: "Researcher steps" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Team answer" })).toContainText("found by Researcher (step 1)");
  await expect(page.getByText("waiting — Tell the team")).toBeVisible(); // a planned step that never ran
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
});
