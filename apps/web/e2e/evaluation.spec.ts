import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const DS_ID = "6c2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const EXP_ID = "7d2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const PROMO_ID = "8e2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const GATE_ID = "9f2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";

const KB = {
  id: KB_ID, name: "Store policies", description: null, embedding_model: "ollama/all-minilm", embedding_dimensions: 384,
  chunk_size: 1000, chunk_overlap: 150, document_count: 1, chunk_count: 2, text_search_config: "english",
  retrieval_strategy: "vector", vector_weight: 1, keyword_weight: 1, rerank_model: null, rerank_method: "llm", graph_model: null,
  answer_defaults: {}, created_at: "2026-11-28T00:00:00Z", updated_at: "2026-11-28T00:00:00Z",
};
const MODELS = {
  data: [{ id: "ollama/qwen3:8b", provider: "ollama", name: "qwen3:8b", local: true, context_length: 40960,
    capabilities: { chat: true, streaming: true, embeddings: false, tools: true, vision: false, thinking: false } }],
  providers: [{ name: "ollama", status: "up", error: null, model_count: 1 }],
};
const CASES = [
  { question: "How long do refunds take?", expected_answer: "Within thirty days.", expected_sources: ["policies"], evidence: ["thirty days"], should_refuse: false, tags: [] },
  { question: "Who is the CEO?", expected_answer: null, expected_sources: [], evidence: [], should_refuse: true, tags: [] },
];
const DATASET = { id: DS_ID, name: "Policy questions", description: null, knowledge_base_id: KB_ID, latest_version: 1, cases: 2, created_at: "", updated_at: "" };
const metrics = (ndcg: number, latency: number) => ({
  recall_at_k: ndcg, precision_at_k: 0.5, mrr: ndcg, ndcg_at_k: ndcg, hit_rate: 1, faithfulness: 0.75, answer_relevance: 1,
  answer_f1: 0.6, citation_correctness: 1, refusal_correct: 1, latency_ms: latency, tokens: 300, cost_usd: null,
});
const counts = { recall_at_k: 1, precision_at_k: 1, mrr: 1, ndcg_at_k: 1, hit_rate: 1, faithfulness: 2, answer_relevance: 2,
  answer_f1: 1, citation_correctness: 1, refusal_correct: 2, latency_ms: 2, tokens: 2, cost_usd: 0 };
const EXPERIMENT = {
  id: EXP_ID, name: "Hybrid vs default", status: "completed", judge_model: "ollama/qwen3:8b", error: null, gate_id: null,
  configs: [{ label: "Baseline", k: 5, min_score: 0.25, model: "ollama/qwen3:8b" }, { label: "Hybrid", strategy: "hybrid", k: 8, min_score: 0.25, model: "ollama/qwen3:8b" }],
  dataset_id: DS_ID, dataset_version: 1, dataset_name: "Policy questions", created_at: "", finished_at: "",
  cases: CASES,
  summary: {
    cases: 2, total: 4, done: 4,
    configs: [
      { index: 0, label: "Baseline", done: 2, errors: 0, metrics: metrics(0.5, 900), counts },
      { index: 1, label: "Hybrid", done: 2, errors: 0, metrics: metrics(1, 1200), counts },
    ],
    comparisons: [
      { config_index: 1, metric: "ndcg_at_k", n: 1, baseline: 0.5, candidate: 1, diff: 0.5, p_value: 1, better: true, significant: false },
      { config_index: 1, metric: "latency_ms", n: 2, baseline: 900, candidate: 1200, diff: 300, p_value: 0.5, better: false, significant: false },
    ],
    suggestion: { config_index: 1, metric: "ndcg_at_k", value: 1, significant: false, promotable: true,
      reason: "Hybrid has the best ndcg_at_k, but the difference to the baseline is not statistically significant on this dataset; consider more questions before promoting it.",
      settings: { answer_defaults: { k: 8, min_score: 0.25 }, retrieval: { retrieval_strategy: "hybrid" } } },
  },
  results: [0, 1].flatMap((ci) => [0, 1].map((qi) => ({
    config_index: ci, case_index: qi, status: "ok", latency_ms: 900 + ci * 300,
    metrics: qi === 0 ? { ndcg_at_k: ci ? 1 : 0.5, faithfulness: 0.75, refusal_correct: 1 } : { refusal_correct: 1 },
    output: qi === 0
      ? { answer: ci ? "Refunds within thirty days [S1]." : "Thirty days [S1].", status: "complete",
        retrieved: [{ rank: 1, title: "policies.md", excerpt: "Refund requests within thirty days", score: 0.8, relevant: true, matched: ["source:policies"] },
          { rank: 2, title: "faq.md", excerpt: "Opening hours", score: 0.3, relevant: false, matched: [] }],
        citations: ["policies.md"], judge: { faithfulness: 0.75, relevance: 1, reason: "Supported by the refund passage." } }
      : { answer: "I could not find that in the documents.", status: "insufficient_evidence", retrieved: [], citations: [], judge: null },
  }))),
};

async function mockApi(page: Page) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.17.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/models", (r) => r.fulfill({ json: MODELS }));
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [KB] } }));
}

test("import a dataset, run an experiment, read the comparison and request a promotion", async ({ page }) => {
  await mockApi(page);
  const violations: string[] = [];
  page.on("console", (m) => { if (m.text().includes("Content Security Policy")) violations.push(m.text()); });
  const sent: [string, unknown][] = [];
  let datasets: unknown[] = [];
  await page.route("**/api/eval-datasets", (r) => {
    if (r.request().method() === "POST") {
      sent.push(["dataset", r.request().postDataJSON()]);
      datasets = [DATASET];
      return r.fulfill({ status: 201, json: { ...DATASET, version: { id: "v1", version: 1, cases: CASES }, versions: [] } });
    }
    return r.fulfill({ json: { data: datasets } });
  });
  await page.route("**/api/eval-experiments", (r) => {
    if (r.request().method() === "POST") { sent.push(["experiment", r.request().postDataJSON()]); return r.fulfill({ status: 202, json: { id: EXP_ID } }); }
    return r.fulfill({ json: { data: [] } });
  });
  await page.route("**/api/eval-gates", (r) => r.fulfill({ json: { data: [] } }));
  await page.route("**/api/eval-promotions", (r) => r.fulfill({ json: { data: [] } }));
  await page.route(`**/api/eval-experiments/${EXP_ID}`, (r) => r.fulfill({ json: EXPERIMENT }));
  await page.route(`**/api/eval-experiments/${EXP_ID}/promotions`, (r) => {
    sent.push(["promote", r.request().postDataJSON()]);
    return r.fulfill({ status: 201, json: { id: PROMO_ID, status: "pending" } });
  });

  await page.goto("/evaluation");
  await expect(page.getByRole("heading", { level: 1, name: "Evaluation Studio" })).toBeVisible();
  const form = page.getByRole("form", { name: "New dataset" });
  await form.getByLabel("Name").fill("Policy questions");
  await form.getByRole("button", { name: "Import dataset" }).click();
  await expect(page.getByRole("list", { name: "Datasets" }).getByRole("link", { name: "Policy questions" })).toBeVisible();
  const ds = sent.find(([k]) => k === "dataset")?.[1] as { name: string; knowledge_base_id: string; import: { format: string; text: string } };
  expect(ds.name).toBe("Policy questions");
  expect(ds.knowledge_base_id).toBe(KB_ID);
  expect(ds.import.format).toBe("csv");
  expect(ds.import.text).toContain("question,expected_answer");

  const exp = page.getByRole("form", { name: "New experiment" });
  await exp.getByLabel("Name", { exact: true }).fill("Hybrid vs default");
  await exp.getByLabel("Judge model (faithfulness, relevance)").selectOption("ollama/qwen3:8b");
  await expect(exp.getByRole("group")).toHaveCount(2);
  await exp.getByRole("button", { name: "Add configuration" }).click();
  await exp.getByRole("button", { name: "Remove Configuration 3" }).click();
  await exp.getByRole("button", { name: "Run experiment" }).click();
  await expect(page).toHaveURL(new RegExp(`/evaluation/experiments/${EXP_ID}$`));
  const body = sent.find(([k]) => k === "experiment")?.[1] as { dataset_id: string; judge_model: string; configs: Record<string, unknown>[] };
  expect(body.dataset_id).toBe(DS_ID);
  expect(body.judge_model).toBe("ollama/qwen3:8b");
  expect(body.configs).toEqual([
    { k: 5, min_score: 0.25, model: "ollama/qwen3:8b" },
    { k: 8, min_score: 0.25, model: "ollama/qwen3:8b", strategy: "hybrid" },
  ]);

  await expect(page.getByRole("heading", { level: 1, name: "Hybrid vs default" })).toBeVisible();
  const table = page.getByRole("table", { name: "Results by configuration" });
  await expect(table.getByRole("row", { name: /NDCG@K/ })).toContainText("1.000 (best)");
  await expect(table.getByRole("row", { name: /Latency/ })).toContainText("900 ms (best)");
  const comparisons = page.getByRole("table", { name: /Compared with the baseline/ });
  await expect(comparisons.getByRole("row", { name: /NDCG@K/ })).toContainText("+0.500 (better)");
  await expect(comparisons.getByRole("row", { name: /Latency/ })).toContainText("+300 ms (worse)");
  await expect(page.getByRole("region", { name: "Suggestion" })).toContainText("not statistically significant");
  await page.getByRole("button", { name: "Request promotion of Hybrid" }).click();
  await expect(page.getByRole("status")).toContainText("waits for approval");
  expect(sent.find(([k]) => k === "promote")?.[1]).toEqual({ config_index: 1 });

  const details = page.getByRole("region", { name: "Question details" });
  await expect(details.getByRole("region", { name: "Hybrid answer" })).toContainText("Refunds within thirty days");
  await expect(details.getByRole("region", { name: "Hybrid answer" }).getByRole("list", { name: "Retrieved passages" }).getByRole("listitem")).toHaveCount(2);
  await expect(details).toContainText("Supported by the refund passage.");
  await details.getByLabel("Question").selectOption("1");
  await expect(details.getByRole("region", { name: "Baseline answer" })).toContainText("Declined: not enough evidence");
  await expect(details).toContainText("Should decline");

  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
  expect(violations).toEqual([]);
});

test("gates with thresholds, promotions with approval and rollback, and dataset versions", async ({ page }) => {
  await mockApi(page);
  const sent: [string, string, unknown][] = [];
  let gates: unknown[] = [];
  let promotion = { id: PROMO_ID, knowledge_base_id: KB_ID, knowledge_base_name: "Store policies", experiment_id: EXP_ID, config_index: 1,
    settings: { retrieval: { retrieval_strategy: "hybrid" } }, previous: null, status: "pending", reason: null,
    requested_by: "alice", decided_by: null as string | null, decided_at: null, rolled_back_by: null, created_at: "" };
  await page.route("**/api/eval-datasets", (r) => r.fulfill({ json: { data: [DATASET] } }));
  await page.route("**/api/eval-experiments", (r) => r.fulfill({ json: { data: [] } }));
  await page.route("**/api/eval-gates", (r) => {
    if (r.request().method() === "POST") {
      const b = r.request().postDataJSON() as Record<string, unknown>;
      sent.push(["POST", "gate", b]);
      gates = [{ id: GATE_ID, dataset_id: DS_ID, dataset_name: "Policy questions", name: b.name, config: b.config, judge_model: null,
        thresholds: b.thresholds, cron: b.cron, next_run_at: null, enabled: true, last_experiment_id: EXP_ID, last_status: "completed",
        last_verdict: { passed: false, failures: [{ metric: "hit_rate", threshold: 0.8, value: 0.5 }], thresholds: b.thresholds } }];
      return r.fulfill({ status: 201, json: gates[0] });
    }
    return r.fulfill({ json: { data: gates } });
  });
  await page.route(`**/api/eval-gates/${GATE_ID}/runs`, (r) => { sent.push(["POST", "run", null]); return r.fulfill({ status: 202, json: { id: EXP_ID } }); });
  await page.route("**/api/eval-promotions", (r) => r.fulfill({ json: { data: [promotion] } }));
  await page.route(`**/api/eval-promotions/${PROMO_ID}/decision`, (r) => {
    sent.push(["POST", "decision", r.request().postDataJSON()]);
    promotion = { ...promotion, status: "approved", decided_by: "bob" };
    return r.fulfill({ json: promotion });
  });
  await page.route(`**/api/eval-promotions/${PROMO_ID}/rollback`, (r) => {
    sent.push(["POST", "rollback", null]);
    promotion = { ...promotion, status: "rolled_back" };
    return r.fulfill({ json: promotion });
  });

  await page.goto("/evaluation");
  const form = page.getByRole("form", { name: "New gate" });
  await form.getByLabel("Name").fill("Nightly");
  await form.getByLabel("Schedule (cron, UTC, optional)").fill("0 3 * * *");
  await form.getByLabel(/Thresholds/).fill("speed >= 1");
  await form.getByRole("button", { name: "Create gate" }).click();
  await expect(form.getByRole("alert")).toHaveText("Unknown metric “speed”.");
  await form.getByLabel(/Thresholds/).fill("hit_rate >= 0.8");
  await form.getByRole("button", { name: "Create gate" }).click();
  const list = page.getByRole("list", { name: "Gates" });
  await expect(list.getByText("Gate failed")).toBeVisible();
  expect(sent[0][2]).toMatchObject({ dataset_id: DS_ID, name: "Nightly", thresholds: { hit_rate: 0.8 }, cron: "0 3 * * *" });
  await list.getByRole("button", { name: "Run gate Nightly" }).click();
  await expect.poll(() => sent.some(([, k]) => k === "run")).toBe(true);

  const promos = page.getByRole("list", { name: "Promotions" });
  await expect(promos.getByText("Waiting for approval")).toBeVisible();
  await promos.getByRole("button", { name: "Approve" }).click();
  await expect(promos.getByText("Approved")).toBeVisible();
  await expect(promos).toContainText("decided by bob");
  await promos.getByRole("button", { name: "Roll back" }).click();
  await expect(promos.getByText("Rolled back")).toBeVisible();
  expect(sent.filter(([, k]) => k === "decision")[0][2]).toEqual({ approve: true });

  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);

  // a dataset's versions and questions
  await page.route(`**/api/eval-datasets/${DS_ID}`, (r) => r.fulfill({ json: {
    ...DATASET, version: { id: "v2", version: 2, cases: CASES, note: "more", created_by: "alice", created_at: "" },
    versions: [{ id: "v2", version: 2, cases: 2, note: "more", created_by: "alice", created_at: "" }, { id: "v1", version: 1, cases: 1, note: null, created_by: "alice", created_at: "" }],
  } }));
  await page.route(`**/api/eval-datasets/${DS_ID}/versions/1`, (r) => r.fulfill({ json: {
    ...DATASET, version: { id: "v1", version: 1, cases: CASES.slice(0, 1), note: null, created_by: "alice", created_at: "" },
    versions: [{ id: "v2", version: 2, cases: 2, note: "more", created_by: "alice", created_at: "" }, { id: "v1", version: 1, cases: 1, note: null, created_by: "alice", created_at: "" }],
  } }));
  await page.goto(`/evaluation/datasets/${DS_ID}`);
  await expect(page.getByRole("heading", { level: 1, name: "Policy questions" })).toBeVisible();
  const questions = page.getByRole("table", { name: /Questions in v2/ });
  await expect(questions.getByRole("row")).toHaveCount(3);
  await page.getByRole("combobox", { name: "Version", exact: true }).selectOption("1");
  await expect(page.getByRole("table", { name: /Questions in v1/ }).getByRole("row")).toHaveCount(2);
  const axe2 = await new AxeBuilder({ page }).analyze();
  expect(axe2.violations).toEqual([]);
});
