import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const MODELS = {
  data: [
    { id: "ollama/qwen3:8b", provider: "ollama", name: "qwen3:8b", local: true, context_length: 40960,
      capabilities: { chat: true, streaming: true, embeddings: false, tools: true, vision: false, thinking: false } },
    { id: "groq/llama-3.3", provider: "groq", name: "llama-3.3", local: false, context_length: null,
      capabilities: { chat: true, streaming: true, embeddings: false, tools: null, vision: null, thinking: null } },
  ],
  providers: [
    { name: "ollama", status: "up", error: null, model_count: 1 },
    { name: "groq", status: "up", error: null, model_count: 1 },
  ],
};

const PROVIDERS = {
  data: [
    { id: null, name: "ollama", kind: "ollama", base_url: "http://localhost:11434", enabled: true, has_api_key: false,
      api_key_hint: null, pricing: {}, source: "builtin", created_at: null },
    { id: "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f", name: "groq", kind: "openai_compatible",
      base_url: "https://api.groq.com/openai/v1", enabled: true, has_api_key: true, api_key_hint: "…a1b2",
      pricing: {}, source: "user", created_at: "2026-11-28T00:00:00Z" },
  ],
};

const USAGE = {
  days: 30,
  data: [
    { provider: "ollama", model: "ollama/qwen3:8b", operation: "chat", requests: 12, errors: 0, cancelled: 1,
      prompt_tokens: 3400, completion_tokens: 2100, tokens_estimated: false, cost_usd: 0, cost_incomplete: false, avg_latency_ms: 2300 },
    { provider: "groq", model: "groq/llama-3.3", operation: "chat", requests: 3, errors: 1, cancelled: 0,
      prompt_tokens: 900, completion_tokens: 400, tokens_estimated: true, cost_usd: null, cost_incomplete: true, avg_latency_ms: 800 },
  ],
  totals: { requests: 15, prompt_tokens: 4300, completion_tokens: 2500, cost_usd: 0, cost_incomplete: true, tokens_estimated: true },
};

function sse(events: [string, unknown][]): string {
  return events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
}

async function mockApi(page: Page) {
  await page.route("**/api/models", (r) => r.fulfill({ json: MODELS }));
  await page.route("**/api/providers", (r) =>
    r.request().method() === "GET" ? r.fulfill({ json: PROVIDERS }) : r.fulfill({ status: 201, json: PROVIDERS.data[1] }));
  await page.route("**/api/usage**", (r) => r.fulfill({ json: USAGE }));
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.2.0", checkedAt: new Date().toISOString(), components: [] } }));
}

test("playground reports a real gateway outage instead of failing silently", async ({ page }) => {
  await page.goto("/playground");
  await expect(page.getByText(/Could not load models/)).toBeVisible();
});

test("playground streams a reply with usage, cost and model", async ({ page }) => {
  await mockApi(page);
  let sent: Record<string, unknown> | null = null;
  await page.route("**/api/chat", async (route) => {
    sent = route.request().postDataJSON() as Record<string, unknown>;
    await route.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: sse([
        ["start", { model: "ollama/qwen3:8b", provider: "ollama", attempts: [] }],
        ["delta", { content: "RAG combines " }],
        ["delta", { content: "retrieval with generation." }],
        ["done", { usage: { prompt_tokens: 30, completion_tokens: 8, total_tokens: 38, estimated: false },
          cost: { usd: 0, currency: "USD", estimated: false }, latency_ms: 1200 }],
      ]),
    });
  });
  await page.goto("/playground");
  await expect(page.getByLabel("Primary model")).toHaveValue("ollama/qwen3:8b");
  await page.getByLabel("Message", { exact: true }).fill("What is RAG?");
  await page.getByLabel("Message", { exact: true }).press("Enter");
  await expect(page.getByText("RAG combines retrieval with generation.")).toBeVisible();
  await expect(page.getByText(/30 in · 8 out \(measured\)/)).toBeVisible();
  expect(sent).toMatchObject({ model: "ollama/qwen3:8b", stream: true });
});

test("providers page lists providers and adds one without echoing the key", async ({ page, isMobile }) => {
  test.skip(isMobile, "form layout covered on desktop");
  await mockApi(page);
  let posted: Record<string, unknown> | null = null;
  await page.route("**/api/providers", async (route) => {
    if (route.request().method() === "POST") {
      posted = route.request().postDataJSON() as Record<string, unknown>;
      return route.fulfill({ status: 201, json: PROVIDERS.data[1] });
    }
    return route.fulfill({ json: PROVIDERS });
  });
  await page.goto("/providers");
  await expect(page.getByText("key …a1b2")).toBeVisible();
  await expect(page.getByText("built-in", { exact: true })).toBeVisible();

  await page.getByLabel("Preset").selectOption("openrouter");
  await expect(page.getByLabel("Base URL")).toHaveValue("https://openrouter.ai/api/v1");
  await page.getByLabel("API key (optional for local servers)").fill("sk-or-secret-value-1234");
  await page.getByLabel("Priced model name").fill("openai/gpt-4.1-mini");
  await page.getByLabel("Input price per million tokens").fill("0.4");
  await page.getByLabel("Output price per million tokens").fill("1.6");
  await page.getByRole("button", { name: "Add provider" }).click();
  await expect.poll(() => posted).not.toBeNull();
  expect(posted).toEqual({ name: "openrouter", kind: "openai_compatible", base_url: "https://openrouter.ai/api/v1",
    api_key: "sk-or-secret-value-1234", pricing: { "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 } } });
  await expect(page.getByLabel("API key (optional for local servers)")).toHaveValue(""); // cleared after save
  expect(await page.content()).not.toContain("sk-or-secret-value-1234");
});

test("costs page separates measured from estimated and flags unknown prices", async ({ page }) => {
  await mockApi(page);
  await page.goto("/costs");
  const groq = page.getByRole("row", { name: /groq\/llama-3\.3/ });
  await expect(groq.getByText("est.")).toBeVisible();
  await expect(groq.getByText("no price")).toBeVisible();
  await expect(page.getByText("some models have no price configured")).toBeVisible();
});

for (const path of ["/playground", "/providers", "/costs"]) {
  test(`no serious accessibility violations on ${path}`, async ({ page }) => {
    await mockApi(page);
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });
}
