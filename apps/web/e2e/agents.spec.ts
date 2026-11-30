import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const RUN_ID = "7c2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const APPROVAL_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";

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
const BUDGETS = { max_steps: 6, max_model_calls: 10, max_tokens: 40000, max_cost_usd: 0.05, max_seconds: 120 };
const CITATION = {
  source: "S1", chunk_id: "c1", document_id: "d1", document_version: 1, title: "policies.md", chunk_index: 0, page: null,
  headings: ["Store policies", "Refunds"], excerpt: "Refund requests must be submitted within thirty days.", score: 0.7, cited: true,
  kind: "document", url: null,
};
const step = (n: number, extra: Record<string, unknown> = {}) => ({
  step: n, kind: "tool_call", note: "looking for the refund window", tool: "search", input: { query: "refund window" },
  observation: "[P1] policies.md > Refunds: Refund requests must be submitted within thirty days.", status: "ok",
  passages: 1, duration_ms: 800, ...extra,
});
const run = (extra: Record<string, unknown> = {}) => ({
  id: RUN_ID, knowledge_base_id: KB_ID, question: "What is the refund window?", model: "ollama/qwen3:8b", status: "succeeded",
  stop_reason: null, budgets: BUDGETS,
  usage: { steps: 1, model_calls: 3, prompt_tokens: 900, completion_tokens: 100, total_tokens: 1000, cost_usd: 0, elapsed_ms: 3200 },
  answer: "Refunds must be requested within thirty days [S1].", answer_status: "complete", citations: [CITATION],
  verification: { method: "lexical", checked: 1, supported: 1, unsupported: [] }, created_at: "2026-11-29T00:00:00Z",
  finished_at: "2026-11-29T00:00:03Z", ...extra,
});
const ANSWER = { answer: "Refunds must be requested within thirty days [S1].", status: "complete", citations: [CITATION],
  uncited: false, verification: { method: "lexical", checked: 1, supported: 1, unsupported: [] }, used_web: false };

function sse(events: [string, unknown][]): string {
  return events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
}

async function mockApi(page: Page, history: unknown[] = []) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.8.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/models", (r) => r.fulfill({ json: MODELS }));
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [KB] } }));
  await page.route("**/api/agent-runs?**", (r) => r.fulfill({ json: { data: history } }));
}

test("a run streams its steps, budget meters and a cited answer", async ({ page }) => {
  await mockApi(page);
  let sent: Record<string, unknown> | null = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/agent-runs`, (r) => {
    sent = r.request().postDataJSON() as Record<string, unknown>;
    return r.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: sse([
        ["run", { id: RUN_ID, budgets: BUDGETS, tools: ["search", "list_documents", "read_document"] }],
        ["step", step(1)],
        ["step", step(2, { kind: "answer", tool: null, input: null, observation: ANSWER.answer, passages: 0 })],
        ["answer", ANSWER],
        ["done", run()],
      ]),
    });
  });
  await page.goto("/agents");
  await expect(page.getByLabel("Knowledge base")).toHaveValue(KB_ID);
  await page.getByLabel("Task for the agent").fill("What is the refund window?");
  await page.getByText("Budgets", { exact: true }).click();
  await page.getByLabel("Budget: Steps").fill("4");
  await page.getByRole("button", { name: "Run agent" }).click();

  const steps = page.getByRole("list", { name: "Agent steps" });
  await expect(steps).toContainText("search “refund window”");
  await expect(steps).toContainText("1 passage");
  await expect(page.getByRole("region", { name: "Agent answer" })).toContainText("Refunds must be requested within thirty days");
  await expect(page.getByRole("region", { name: "Agent answer" })).toContainText("All 1 cited statement matched their sources");
  await expect(page.getByRole("list", { name: "Cited sources" })).toContainText("policies.md");
  await expect(page.getByText("Finished")).toBeVisible();
  await expect(page.getByRole("meter", { name: "Steps" })).toHaveAttribute("aria-valuenow", "1");
  await expect(page.getByText("1,000 / 40,000")).toBeVisible();
  expect(sent).toEqual({ question: "What is the refund window?", model: "ollama/qwen3:8b", verify: "lexical",
    budgets: { ...BUDGETS, max_steps: 4 } });

  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("an action with side effects waits for approval, and the decision continues the run", async ({ page }) => {
  await mockApi(page);
  const pending = step(2, { tool: "send_email", input: { to: "team@example.com" }, observation: "Waiting for a person to approve this action.",
    status: "awaiting_approval", passages: 0 });
  await page.route(`**/api/knowledge-bases/${KB_ID}/agent-runs`, (r) => r.fulfill({
    headers: { "Content-Type": "text/event-stream" },
    body: sse([
      ["run", { id: RUN_ID, budgets: BUDGETS, tools: [] }],
      ["step", step(1)],
      ["step", pending],
      ["approval", { id: APPROVAL_ID, step: 2, tool: "send_email", input: { to: "team@example.com" } }],
      ["done", run({ status: "awaiting_approval", answer: null, answer_status: null, citations: [], verification: null })],
    ]),
  }));
  let decision: Record<string, unknown> | null = null;
  await page.route(`**/api/agent-runs/${RUN_ID}/approvals/${APPROVAL_ID}`, (r) => {
    decision = r.request().postDataJSON() as Record<string, unknown>;
    return r.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: sse([
        ["step", { ...pending, status: "denied", observation: "The user denied this action." }],
        ["step", step(3, { kind: "answer", tool: null, input: null, observation: ANSWER.answer, passages: 0 })],
        ["answer", ANSWER],
        ["done", run()],
      ]),
    });
  });
  await page.goto("/agents");
  await page.getByLabel("Task for the agent").fill("Email the team the refund window");
  await page.getByRole("button", { name: "Run agent" }).click();

  const approval = page.getByRole("region", { name: "Approval needed" });
  await expect(approval).toContainText("The agent wants to run “send_email”");
  await expect(approval).toContainText("team@example.com");
  await expect(page.getByText("Waiting for your approval")).toBeVisible();
  await approval.getByRole("button", { name: "Deny" }).click();

  await expect(page.getByRole("region", { name: "Approval needed" })).toHaveCount(0);
  await expect(page.getByRole("list", { name: "Agent steps" })).toContainText("denied");
  await expect(page.getByRole("region", { name: "Agent answer" })).toBeVisible();
  expect(decision).toEqual({ approve: false, stream: true });
});

test("stored runs can be reopened from the history with their stop reason", async ({ page }) => {
  await mockApi(page, [{ id: RUN_ID, knowledge_base_id: KB_ID, question: "Refund and shipping?", model: "ollama/qwen3:8b",
    status: "stopped", stop_reason: "max_steps", usage: { steps: 2 }, created_at: "2026-11-29T00:00:00Z" }]);
  await page.route(`**/api/agent-runs/${RUN_ID}`, (r) => r.fulfill({ json: {
    ...run({ status: "stopped", stop_reason: "max_steps", question: "Refund and shipping?" }),
    options: {}, approvals: [],
    steps: [step(1), step(2, { input: { query: "shipping" } }), step(3, { kind: "stop", tool: null, input: null, observation: "Stopped: max_steps.", passages: 0 })],
  } }));
  await page.goto("/agents");
  const history = page.getByRole("navigation", { name: "Agent run history" });
  await expect(history).toContainText("Stopped by a budget · 2 steps");
  await history.getByRole("button", { name: /^Refund and shipping\?/ }).click();
  await expect(page.getByText("Step limit reached")).toBeVisible();
  await expect(page.getByRole("list", { name: "Agent steps" })).toContainText("search “shipping”");
  await expect(page.getByLabel("Task for the agent")).toHaveValue("Refund and shipping?");
});

test("real backend path: gateway down is reported on the agents page", async ({ page }) => {
  await page.goto("/agents");
  await expect(page.getByRole("alert").first()).toBeVisible();
});

test("an MCP tool that is not marked read-only asks first, and tool results are cited", async ({ page }) => {
  await mockApi(page);
  const pending = step(1, { tool: "mcp_orders_send_note", input: { to: "ops" }, observation: "Waiting for a person to approve this action.",
    status: "awaiting_approval", passages: 0 });
  await page.route(`**/api/knowledge-bases/${KB_ID}/agent-runs`, (r) => r.fulfill({
    headers: { "Content-Type": "text/event-stream" },
    body: sse([
      ["run", { id: RUN_ID, budgets: BUDGETS, tools: ["search", "mcp_orders_send_note"] }],
      ["step", pending],
      ["approval", { id: APPROVAL_ID, step: 1, tool: "mcp_orders_send_note", input: { to: "ops" } }],
      ["done", run({ status: "awaiting_approval", answer: null, answer_status: null, citations: [], verification: null })],
    ]),
  }));
  const toolCitation = { ...CITATION, source: "T1", kind: "tool", tool: "orders.send_note", title: "Tool result: orders.send_note",
    excerpt: "Note sent to ops.", chunk_id: "", document_id: "" };
  await page.route(`**/api/agent-runs/${RUN_ID}/approvals/${APPROVAL_ID}`, (r) => r.fulfill({
    headers: { "Content-Type": "text/event-stream" },
    body: sse([
      ["step", { ...pending, status: "ok", observation: "orders.send_note returned: Note sent to ops." }],
      ["answer", { ...ANSWER, answer: "I sent the note [T1].", citations: [toolCitation] }],
      ["done", run()],
    ]),
  }));
  await page.goto("/agents");
  await page.getByLabel("Task for the agent").fill("Tell ops to restock");
  await page.getByRole("button", { name: "Run agent" }).click();
  const approval = page.getByRole("region", { name: "Approval needed" });
  await expect(approval).toContainText("The agent wants to run “mcp_orders_send_note”");
  await expect(approval).toContainText("external MCP tool that is not marked read-only");
  await approval.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("list", { name: "Cited sources" })).toContainText("(from the orders.send_note tool)");
});
