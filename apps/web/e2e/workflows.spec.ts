import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const WF_ID = "6c2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const RUN_ID = "7d2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const APPROVAL_ID = "8e2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const TRIGGER_ID = "9f2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";

const KB = {
  id: KB_ID, name: "Store policies", description: null, embedding_model: "ollama/all-minilm", embedding_dimensions: 384,
  chunk_size: 1000, chunk_overlap: 150, document_count: 1, chunk_count: 2, text_search_config: "english",
  retrieval_strategy: "hybrid", vector_weight: 1, keyword_weight: 1, rerank_model: null, rerank_method: "llm", graph_model: null,
  created_at: "2026-11-28T00:00:00Z", updated_at: "2026-11-28T00:00:00Z",
};
const MODELS = {
  data: [{ id: "ollama/qwen3:8b", provider: "ollama", name: "qwen3:8b", local: true, context_length: 40960,
    capabilities: { chat: true, streaming: true, embeddings: false, tools: true, vision: false, thinking: false } }],
  providers: [{ name: "ollama", status: "up", error: null, model_count: 1 }],
};
const START = { nodes: [{ id: "start", type: "trigger", config: {}, position: { x: 0, y: 0 } }], edges: [] };
const version = (v: number, state: string, note: string | null = null) => ({
  id: `v${v}`, version: v, state, note, created_by: "api-key", created_at: "2026-11-30T00:00:00Z", published_at: state === "published" ? "2026-11-30T00:00:00Z" : null,
});

async function mockApi(page: Page) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.16.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/models", (r) => r.fulfill({ json: MODELS }));
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [KB] } }));
}

test("create a workflow, build it with the keyboard-accessible panel, save, publish and run with an approval", async ({ page }) => {
  await mockApi(page);
  const violations: string[] = [];
  page.on("console", (m) => { if (m.text().includes("Content Security Policy")) violations.push(m.text()); });
  const sent: [string, unknown][] = [];
  let graph = START as { nodes: unknown[]; edges: unknown[] };
  let versions = [version(1, "draft")];
  let problems: unknown[] = [{ node: null, message: "a workflow needs at least one output" }];
  let runState: Record<string, unknown> | null = null;
  const detail = () => ({ id: WF_ID, name: "Refund helper", description: null, created_at: "", updated_at: "",
    draft: { ...versions.find((v) => v.state === "draft"), graph }, problems, versions, triggers: [] });

  await page.route("**/api/workflows", (r) => {
    if (r.request().method() === "POST") { sent.push(["create", r.request().postDataJSON()]); return r.fulfill({ status: 201, json: detail() }); }
    return r.fulfill({ json: { data: [] } });
  });
  await page.route("**/api/workflow-runs", (r) => r.fulfill({ json: { data: [] } }));
  await page.route(`**/api/workflows/${WF_ID}`, (r) => r.fulfill({ json: detail() }));
  await page.route(`**/api/workflows/${WF_ID}/draft`, (r) => {
    const body = r.request().postDataJSON() as { graph: typeof graph };
    sent.push(["draft", body]);
    graph = body.graph;
    problems = [];
    return r.fulfill({ json: { draft: { ...versions[0], graph }, problems: [] } });
  });
  await page.route(`**/api/workflows/${WF_ID}/publish`, (r) => {
    sent.push(["publish", r.request().postDataJSON()]);
    versions = [version(1, "published", "first")];
    return r.fulfill({ json: { ...versions[0], graph } });
  });
  await page.route(`**/api/workflow-runs?workflow_id=${WF_ID}`, (r) => r.fulfill({ json: { data: runState ? [runState] : [] } }));
  await page.route(`**/api/workflows/${WF_ID}/runs`, (r) => {
    sent.push(["run", r.request().postDataJSON()]);
    runState = { id: RUN_ID, workflow_id: WF_ID, status: "awaiting_approval", trigger: "test", input: {}, output: null, error: null,
      usage: { steps: 1, model_calls: 0, tokens: 0, elapsed_ms: 5 }, created_at: "2026-11-30T00:00:00Z", finished_at: null };
    return r.fulfill({ status: 202, json: runState });
  });
  await page.route(`**/api/workflow-runs/${RUN_ID}`, (r) => r.fulfill({ json: { ...runState, version: 1, graph,
    steps: [{ node_id: "start", node_type: "trigger", status: "ok", output: { q: 1 }, usage: {}, duration_ms: 1, child_kind: null, child_id: null },
      { node_id: "approval1", node_type: "approval", status: (runState?.status === "succeeded" ? "ok" : "waiting"), output: null, usage: {}, duration_ms: 0, child_kind: null, child_id: null }],
    approvals: [{ id: APPROVAL_ID, node_id: "approval1", request: { kind: "approval", message: "Send the reply?" },
      status: runState?.status === "succeeded" ? "approved" : "pending", decided_by: null }] } }));
  await page.route(`**/api/workflow-runs/${RUN_ID}/approvals/${APPROVAL_ID}`, (r) => {
    sent.push(["approve", r.request().postDataJSON()]);
    runState = { ...runState, status: "succeeded", output: { value: "ok" } };
    return r.fulfill({ json: runState });
  });

  await page.goto("/workflows");
  await page.getByLabel("Name").fill("Refund helper");
  await page.getByRole("button", { name: "New workflow" }).click();
  await expect(page).toHaveURL(new RegExp(`/workflows/${WF_ID}$`));
  expect(sent[0]).toEqual(["create", { name: "Refund helper" }]);
  await expect(page.getByRole("region", { name: "Workflow problems" })).toContainText("needs at least one output");
  await expect(page.getByRole("button", { name: "Publish", exact: true })).toBeDisabled();

  const panel = page.getByRole("region", { name: "Nodes" });
  await panel.getByLabel("Add a node").selectOption({ label: "Approval" });
  await panel.getByRole("button", { name: "Add" }).click();
  await panel.getByLabel("Message *").fill("Send the reply?");
  await panel.getByLabel("Add a node").selectOption({ label: "Output" });
  await panel.getByRole("button", { name: "Add" }).click();
  await panel.getByLabel("Value (expression) *").fill("'ok'");
  await panel.getByRole("list", { name: "Node list" }).getByRole("button", { name: "start", exact: true }).click();
  await panel.getByLabel("Connect to").selectOption("approval1");
  await panel.getByRole("button", { name: "Connect" }).click();
  await panel.getByRole("list", { name: "Node list" }).getByRole("button", { name: "approval1", exact: true }).click();
  await panel.getByLabel("Output", { exact: true }).selectOption("approved");
  await panel.getByLabel("Connect to").selectOption("output1");
  await panel.getByRole("button", { name: "Connect" }).click();
  await expect(panel.getByLabel("Connect to").locator("option", { hasText: /^start$/ })).toHaveCount(0); // never a target
  await expect(page.getByText("unsaved changes")).toBeVisible();
  await expect(page.getByRole("button", { name: "Test the draft" })).toBeDisabled();
  const axe = await new AxeBuilder({ page }).exclude(".react-flow").analyze();
  expect(axe.violations).toEqual([]);
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByText("Saved. The draft is valid.")).toBeVisible();
  const saved = sent.find(([k]) => k === "draft")![1] as { graph: { nodes: { id: string; config: unknown }[]; edges: unknown[] } };
  expect(saved.graph.nodes.map((n) => n.id)).toEqual(["start", "approval1", "output1"]);
  expect(saved.graph.edges).toEqual([{ source: "start", target: "approval1", handle: "out" }, { source: "approval1", target: "output1", handle: "approved" }]);
  expect(saved.graph.nodes[1].config).toEqual({ message: "Send the reply?" });

  page.once("dialog", (d) => d.accept("first"));
  await page.getByRole("button", { name: "Publish", exact: true }).click();
  await expect(page.getByText("Published version 1.")).toBeVisible();
  expect(sent.find(([k]) => k === "publish")![1]).toEqual({ note: "first" });

  await page.getByLabel("Input (JSON)").fill('{"q": 1}');
  await page.getByRole("button", { name: "Test the draft" }).click();
  expect(sent.find(([k]) => k === "run")![1]).toEqual({ input: { q: 1 }, test: true, trigger: "manual" });
  const approval = page.getByRole("region", { name: "Approval needed" });
  await expect(approval).toContainText("Send the reply?");
  await approval.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("region", { name: "Run" }).getByText("Succeeded")).toBeVisible();
  expect(sent.find(([k]) => k === "approve")![1]).toEqual({ approve: true });
  expect(violations).toEqual([]);
});

test("templates, versions diff and triggers", async ({ page }) => {
  await mockApi(page);
  const sent: [string, unknown][] = [];
  const templates = [
    { key: "document-qa", name: "Document Q&A", description: "Answer from a knowledge base.", input: {}, node_types: ["trigger", "answer", "condition", "output"] },
    { key: "triage-approval", name: "Triage with approval", description: "Urgent messages need approval.", input: {}, node_types: ["trigger", "approval"] },
  ];
  let triggers: unknown[] = [];
  const graph = { nodes: [...START.nodes, { id: "out", type: "output", config: { value: "1" }, position: { x: 0, y: 120 } }],
    edges: [{ source: "start", target: "out", handle: "out" }] };
  const detail = () => ({ id: WF_ID, name: "Document Q&A", description: "Answer from a knowledge base.", created_at: "", updated_at: "",
    draft: { ...version(3, "draft"), graph }, problems: [], versions: [version(3, "draft"), version(2, "published", "faster"), version(1, "published")], triggers });
  await page.route("**/api/workflow-templates", (r) => r.fulfill({ json: { data: templates } }));
  await page.route("**/api/workflows", (r) => { sent.push(["create", r.request().postDataJSON()]); return r.fulfill({ status: 201, json: detail() }); });
  await page.route(`**/api/workflows/${WF_ID}`, (r) => r.fulfill({ json: detail() }));
  await page.route(`**/api/workflow-runs?workflow_id=${WF_ID}`, (r) => r.fulfill({ json: { data: [] } }));
  await page.route(`**/api/workflows/${WF_ID}/diff?from=1&to=2`, (r) => r.fulfill({ json: { from: 1, to: 2, nodes_added: ["check"], nodes_removed: [], nodes_changed: ["answer"], edges_added: [["answer", "check", "out"]], edges_removed: [] } }));
  await page.route(`**/api/workflows/${WF_ID}/rollback`, (r) => { sent.push(["rollback", r.request().postDataJSON()]); return r.fulfill({ json: { draft: null } }); });
  await page.route(`**/api/workflows/${WF_ID}/triggers`, (r) => {
    const body = r.request().postDataJSON() as { kind: string; cron?: string };
    sent.push(["trigger", body]);
    const t = { id: TRIGGER_ID, kind: body.kind, cron: body.cron ?? null, enabled: true, next_run_at: body.cron ? "2026-12-01T09:00:00Z" : null, last_fired_at: null, input: {} };
    triggers = [...triggers, t];
    return r.fulfill({ status: 201, json: body.kind === "webhook" ? { ...t, secret: "whsec_example_secret_value" } : t });
  });

  await page.goto("/workflow-templates");
  await expect(page.getByRole("list", { name: "Templates" }).getByRole("listitem")).toHaveCount(2);
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
  await page.getByRole("button", { name: "Use “Document Q&A”" }).click();
  await expect(page).toHaveURL(new RegExp(`/workflows/${WF_ID}$`));
  expect(sent[0][1]).toMatchObject({ template: { key: "document-qa", knowledge_base_id: KB_ID, model: "ollama/qwen3:8b" } });

  const versions = page.getByRole("region", { name: "Versions" });
  await versions.getByRole("button", { name: "Changes from v1" }).click();
  await expect(page.getByRole("region", { name: "Version changes" })).toContainText("nodes added: check");
  await expect(page.getByRole("region", { name: "Version changes" })).toContainText("edges added: answer → check → out");
  page.once("dialog", (d) => d.accept());
  await versions.getByRole("button", { name: "Restore v1 into the draft" }).click();
  await expect.poll(() => sent.some(([k]) => k === "rollback")).toBe(true);

  const t = page.getByRole("region", { name: "Triggers" });
  await t.getByLabel("Schedule (cron, UTC)").fill("0 9 * * 1-5");
  await t.getByRole("button", { name: "Add schedule" }).click();
  await t.getByRole("button", { name: "Add webhook" }).click();
  await expect(page.getByLabel("Signing secret")).toHaveText("whsec_example_secret_value");
  expect(sent.filter(([k]) => k === "trigger").map(([, b]) => b)).toEqual([{ kind: "schedule", cron: "0 9 * * 1-5" }, { kind: "webhook" }]);
  await t.getByRole("button", { name: "I have stored it" }).click();
  await expect(page.getByText("whsec_example_secret_value")).toHaveCount(0);
});
