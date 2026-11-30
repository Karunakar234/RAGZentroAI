import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

import { NAVIGATION } from "../src/lib/navigation";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const CONV_ID = "7c2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const DOC_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
const PROMPT_ID = "1b2c3d4e-5f6a-4b7c-8d9e-0f1a2b3c4d5e";
const KEY_ID = "2c3d4e5f-6a7b-4c8d-9e0f-1a2b3c4d5e6f";
const PROVIDER_ID = "3d4e5f6a-7b8c-4d9e-8f0a-1b2c3d4e5f6a";

const KB = {
  id: KB_ID, name: "Store policies", description: null, embedding_model: "ollama/all-minilm", embedding_dimensions: 384,
  chunk_size: 1000, chunk_overlap: 150, document_count: 1, chunk_count: 2, text_search_config: "english",
  retrieval_strategy: "hybrid", vector_weight: 1, keyword_weight: 1, rerank_model: null, rerank_method: "llm", graph_model: null,
  created_at: "2026-11-28T00:00:00Z", updated_at: "2026-11-28T00:00:00Z",
};
const cap = (chat: boolean) => ({ chat, streaming: chat, embeddings: !chat, tools: false, vision: false, thinking: false });
const MODELS = {
  data: [
    { id: "ollama/qwen3:8b", provider: "ollama", name: "qwen3:8b", local: true, context_length: 40960, capabilities: cap(true) },
    { id: "ollama/llama3.2:3b", provider: "ollama", name: "llama3.2:3b", local: true, context_length: 8192, capabilities: cap(true) },
    { id: "ollama/all-minilm", provider: "ollama", name: "all-minilm", local: true, context_length: 512, capabilities: cap(false) },
  ],
  providers: [{ name: "ollama", status: "up", error: null, model_count: 3 }],
};
const PROMPT = {
  id: PROMPT_ID, name: "Policy question", description: "Asks about a policy", version: 1,
  template: "What is the {{policy}} window?", variables: ["policy"], created_at: "2026-11-30T00:00:00Z", updated_at: "2026-11-30T00:00:00Z",
};
const OPENAPI = {
  info: { title: "RAGZentro AI API", version: "0.15.0" },
  paths: {
    "/api/v1/prompts": { get: { tags: ["Prompts"], summary: "List prompts" }, post: { tags: ["Prompts"], summary: "Create a prompt", requestBody: {} } },
    "/api/v1/api-keys": { get: { tags: ["API keys"], summary: "List keys" } },
  },
};
const hit = (id: string, title: string) => ({
  id, chunk_index: 0, content: `${title} text`, page_number: null, metadata: {}, document_id: DOC_ID, title, score: 0.5,
  vector_score: 0.5, keyword_score: null, keyword_coverage: null, vector_rank: 1, keyword_rank: null,
});

async function mockApi(page: Page) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.15.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/models", (r) => r.fulfill({ json: MODELS }));
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [KB] } }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents`, (r) => r.fulfill({ json: { data: [{ id: DOC_ID, filename: "refund-policy.md" }] } }));
  await page.route("**/api/conversations**", (r) => r.fulfill({ json: { data: [{ id: CONV_ID, title: "Refund window", knowledge_base_id: KB_ID }] } }));
  await page.route("**/api/agent-runs**", (r) => r.fulfill({ json: { data: [] } }));
  await page.route("**/api/orchestrations**", (r) => r.fulfill({ json: { data: [] } }));
  await page.route("**/api/memory-settings", (r) => r.fulfill({ json: { paused: false, recall: true } }));
}

test("every page in the navigation is reachable and none is a dead link", async ({ page }) => {
  await mockApi(page);
  const available = NAVIGATION.flatMap((g) => g.items).filter((i) => i.available && !i.href.includes("["));
  expect(available.map((i) => i.href)).toEqual(expect.arrayContaining(["/rag-studio", "/prompts", "/embeddings", "/developers", "/api-keys", "/settings"]));
  for (const item of available) {
    const res = await page.goto(item.href);
    expect(res?.status(), item.href).toBe(200);
    await expect(page.getByRole("heading", { level: 1 }).first(), item.href).toBeVisible();
  }
});

test("pages are served with a nonce-based CSP and render without violations", async ({ page }) => {
  await mockApi(page);
  const violations: string[] = [];
  page.on("console", (m) => { if (m.text().includes("Content Security Policy")) violations.push(m.text()); });
  const res = await page.goto("/prompts");
  const csp = res?.headers()["content-security-policy"] ?? "";
  expect(csp).toMatch(/script-src 'self' 'nonce-[A-Za-z0-9+/=]+' 'strict-dynamic'/);
  expect(csp).not.toContain("unsafe-inline");
  expect(csp).toContain("frame-ancestors 'none'");
  const again = await page.request.get("/prompts");
  expect(again.headers()["content-security-policy"]).not.toBe(csp); // a fresh nonce per request
  await page.getByRole("button", { name: "New prompt" }).click(); // hydrated: scripts were allowed to run
  await expect(page.getByRole("form", { name: "New prompt" })).toBeVisible();
  for (const path of ["/", "/chat", "/settings", "/developers"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
  }
  expect(violations).toEqual([]);
});

test("the command palette finds pages, data and actions from the keyboard", async ({ page, isMobile }) => {
  test.skip(isMobile, "keyboard shortcut; the mobile header button opens the same dialog");
  await mockApi(page);
  await page.goto("/");
  await page.keyboard.press("Control+k");
  const dialog = page.getByRole("dialog", { name: "Command palette" });
  await expect(dialog).toBeVisible();
  const input = dialog.getByRole("combobox", { name: "Search everything" });
  await expect(input).toBeFocused();
  await input.fill("refund");
  await expect(dialog.getByRole("option", { name: /refund-policy\.md/ })).toBeVisible();
  await expect(dialog.getByRole("option", { name: "Refund window" })).toBeVisible();
  const axe = await new AxeBuilder({ page }).include("dialog").analyze();
  expect(axe.violations).toEqual([]);
  await input.press("Tab"); // focus stays in the palette
  await expect(input).toBeFocused();
  await input.fill("api key");
  await expect(dialog.getByRole("option").first()).toContainText("Create an API key");
  await input.press("ArrowDown");
  await expect(dialog.getByRole("option", { name: /^API Keys/ })).toHaveAttribute("aria-selected", "true");
  await input.press("Enter");
  await expect(page).toHaveURL(/\/api-keys$/);
  await expect(dialog).toBeHidden();
  await page.keyboard.press("Control+k");
  await page.getByRole("combobox", { name: "Search everything" }).fill("theme");
  await page.keyboard.press("Enter");
  await expect(page.locator("html")).not.toHaveClass(/dark/);
  await page.keyboard.press("Control+k");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
});

test("on small screens a menu opens the full navigation", async ({ page, isMobile }) => {
  test.skip(!isMobile, "mobile layout only");
  await mockApi(page);
  await page.goto("/");
  await expect(page.getByRole("complementary", { name: "Primary" })).toBeHidden();
  await page.getByRole("button", { name: "Open menu" }).click();
  const menu = page.getByRole("dialog", { name: "Menu" });
  await expect(menu).toBeVisible();
  const axe = await new AxeBuilder({ page }).include("dialog").analyze();
  expect(axe.violations).toEqual([]);
  await menu.getByRole("link", { name: "Prompt Library" }).click();
  await expect(page).toHaveURL(/\/prompts$/);
  await expect(menu).toBeHidden();
  await page.getByRole("button", { name: "Search & commands" }).click();
  await expect(page.getByRole("dialog", { name: "Command palette" })).toBeVisible();
});

test("prompt library: create, version, render and ask in chat", async ({ page }) => {
  await mockApi(page);
  const sent: unknown[] = [];
  let prompts = [PROMPT];
  const detail = () => ({ ...prompts[0], versions: [{ version: prompts[0].version, template: prompts[0].template, variables: prompts[0].variables, note: null, created_by: "api-key", created_at: "2026-11-30T00:00:00Z" }] });
  await page.route("**/api/prompts**", (r) => {
    const url = new URL(r.request().url());
    if (url.pathname === "/api/prompts" && r.request().method() === "POST") {
      sent.push(r.request().postDataJSON());
      return r.fulfill({ status: 201, json: PROMPT });
    }
    if (url.pathname === "/api/prompts") return r.fulfill({ json: { data: prompts } });
    if (url.pathname.endsWith("/versions")) {
      sent.push(r.request().postDataJSON());
      prompts = [{ ...PROMPT, version: 2, template: "Explain the {{policy}} rules for {{product}}.", variables: ["policy", "product"] }];
      return r.fulfill({ status: 201, json: { version: 2, variables: ["policy", "product"] } });
    }
    if (url.pathname.endsWith("/render")) {
      sent.push(r.request().postDataJSON());
      return r.fulfill({ json: { text: "Explain the refund rules for shoes." } });
    }
    return r.fulfill({ json: detail() });
  });
  await page.goto("/prompts?new=1");
  const form = page.getByRole("form", { name: "New prompt" });
  await form.getByLabel("Name").fill("Policy question");
  await form.getByLabel("Template").fill("What is the {{policy window?");
  await expect(form.getByText(/Unbalanced/)).toBeVisible();
  await form.getByLabel("Template").fill("What is the {{policy}} window?");
  await expect(form.getByText("policy", { exact: true })).toBeVisible();
  await form.getByRole("button", { name: "Save version 1" }).click();
  expect(sent[0]).toMatchObject({ name: "Policy question", template: "What is the {{policy}} window?" });

  await page.getByLabel("Template").fill("Explain the {{policy}} rules for {{product}}.");
  await page.getByLabel("What changed (optional)").fill("more specific");
  await page.getByRole("button", { name: "Save as v2" }).click();
  expect(sent[1]).toEqual({ template: "Explain the {{policy}} rules for {{product}}.", note: "more specific" });
  const tryIt = page.getByRole("region", { name: "Try the prompt" });
  await tryIt.getByLabel("policy").fill("refund");
  await expect(tryIt.getByLabel("Preview")).toHaveText("Explain the refund rules for {{product}}.");
  await tryIt.getByLabel("product").fill("shoes");
  await tryIt.getByRole("button", { name: "Check on the server" }).click();
  expect(sent[2]).toEqual({ version: 2, variables: { policy: "refund", product: "shoes" } });
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
  await tryIt.getByRole("button", { name: "Ask in chat" }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await expect(page.getByLabel("Question", { exact: true })).toHaveValue("Explain the refund rules for shoes.");
});

test("API keys: the key is shown once, listed by hint and can be revoked", async ({ page }) => {
  await mockApi(page);
  const SECRET = "rgz_00000000000000000000000000000001_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789wxyz";
  const row = { id: KEY_ID, name: "ApplyZentro", hint: "…wxyz", status: "active", created_by: "api-key", created_at: new Date().toISOString(), expires_at: null, last_used_at: null, revoked_at: null };
  let keys: typeof row[] = [];
  const sent: unknown[] = [];
  await page.route("**/api/api-keys", (r) => {
    if (r.request().method() === "POST") {
      sent.push(r.request().postDataJSON());
      keys = [row];
      return r.fulfill({ status: 201, json: { ...row, key: SECRET } });
    }
    return r.fulfill({ json: { data: keys } });
  });
  await page.route(`**/api/api-keys/${KEY_ID}`, (r) => { keys = [{ ...row, status: "revoked" }]; return r.fulfill({ status: 204 }); });
  await page.goto("/api-keys");
  await page.getByLabel("Name").fill("ApplyZentro");
  await page.getByLabel("Expires").selectOption({ label: "Never" });
  await page.getByRole("button", { name: "Create key" }).click();
  expect(sent[0]).toEqual({ name: "ApplyZentro" });
  await expect(page.getByLabel("API key", { exact: true })).toHaveText(SECRET);
  await expect(page.getByRole("cell", { name: "rgz_…wxyz" })).toBeVisible();
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
  await page.getByRole("button", { name: "I have stored it" }).click();
  await expect(page.getByText(SECRET)).toHaveCount(0); // gone from the page for good
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Revoke ApplyZentro" }).click();
  await expect(page.getByText("revoked")).toBeVisible();
});

test("developer portal lists the gateway's operations with a curl example", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/openapi", (r) => r.fulfill({ json: OPENAPI }));
  await page.goto("/developers");
  await expect(page.getByText("3 operations, generated from the gateway")).toBeVisible();
  await page.getByLabel("Filter operations").fill("prompt");
  await expect(page.getByRole("region", { name: "API keys" })).toHaveCount(0);
  await page.getByRole("button", { name: /POST\s*\/api\/v1\/prompts/ }).click();
  const example = page.getByLabel("curl example", { exact: true });
  await expect(example).toContainText(`curl -X POST "$RAGZ_API_URL/api/v1/prompts"`);
  await expect(example).toContainText("Bearer $RAGZ_API_KEY");
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
});

test("RAG strategy studio compares strategies on one query", async ({ page }) => {
  await mockApi(page);
  const asked: unknown[] = [];
  await page.route(`**/api/knowledge-bases/${KB_ID}/search`, (r) => {
    const body = r.request().postDataJSON() as { strategy: string };
    asked.push(body.strategy);
    const data = body.strategy === "keyword" ? [hit("c2", "shipping.md")] : [hit("c1", "refund-policy.md"), hit("c2", "shipping.md")];
    return r.fulfill({ json: { query: "refund", strategy: body.strategy, timings_ms: { total: 12 }, rerank_error: null, data } });
  });
  await page.goto("/rag-studio");
  await page.getByLabel("Query").fill("How long do refunds take?");
  await page.getByRole("button", { name: "Compare" }).click();
  await expect(page.getByRole("region", { name: "Keyword results" })).toContainText("50% shared with the first");
  await expect(page.getByRole("region", { name: "Semantic results" })).toContainText("refund-policy.md");
  expect(asked.sort()).toEqual(["hybrid", "keyword", "vector"]);
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
});

test("embeddings and settings show real configuration; the default model is used in chat", async ({ page }) => {
  await mockApi(page);
  await page.goto("/embeddings");
  await expect(page.getByRole("list", { name: "Embedding models" })).toContainText("ollama/all-minilm");
  await expect(page.getByRole("list", { name: "Embedding models" })).toContainText("in use");
  await page.goto("/settings");
  await page.getByLabel("Default chat model").selectOption("ollama/llama3.2:3b");
  await expect(page.getByRole("status").filter({ hasText: "Saved on this browser." })).toBeVisible();
  await expect(page.getByText("Remembering new facts:")).toContainText("on");
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
  await page.goto("/chat");
  await expect(page.getByRole("combobox", { name: /^Model/ }).first()).toHaveValue("ollama/llama3.2:3b");
});

test("conversations can be renamed and exported; providers edited in place", async ({ page }) => {
  await mockApi(page);
  const sent: unknown[] = [];
  await page.route(`**/api/conversations/${CONV_ID}`, (r) => { sent.push([r.request().method(), r.request().postDataJSON()]); return r.fulfill({ json: { id: CONV_ID, title: "Refunds" } }); });
  await page.goto("/chat");
  page.once("dialog", (d) => d.accept("Refunds"));
  await page.getByRole("button", { name: "Rename conversation Refund window" }).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]).toEqual(["PATCH", { title: "Refunds" }]);
  await expect(page.getByRole("link", { name: "Export conversation Refund window" })).toHaveAttribute("href", `/api/conversations/${CONV_ID}/export`);

  await page.route("**/api/providers", (r) => r.fulfill({ json: { data: [
    { id: null, name: "ollama", kind: "ollama", base_url: "http://localhost:11434", enabled: true, has_api_key: false, api_key_hint: null, pricing: {}, source: "builtin", created_at: null },
    { id: PROVIDER_ID, name: "groq", kind: "openai_compatible", base_url: "https://api.groq.com/openai/v1", enabled: true, has_api_key: true, api_key_hint: "…1234", pricing: {}, source: "user", created_at: "2026-11-30T00:00:00Z" },
  ] } }));
  await page.route(`**/api/providers/${PROVIDER_ID}`, (r) => { sent.push([r.request().method(), r.request().postDataJSON()]); return r.fulfill({ json: {} }); });
  await page.goto("/providers");
  await page.getByRole("button", { name: "Edit provider groq" }).click();
  const dialog = page.getByRole("dialog", { name: "Edit provider groq" });
  await dialog.getByLabel(/New API key/).fill("sk-new-key-5678");
  await dialog.getByLabel("Enabled").click();
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toBeHidden();
  expect(sent[1]).toEqual(["PATCH", { enabled: false, api_key: "sk-new-key-5678" }]);
});
