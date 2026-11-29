import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const DOC_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";

const KB = {
  id: KB_ID, name: "Product docs", description: "Manuals and FAQs", embedding_model: "ollama/nomic-embed-text",
  embedding_dimensions: 768, chunk_size: 1000, chunk_overlap: 150, document_count: 1, chunk_count: 2,
  text_search_config: "english", retrieval_strategy: "hybrid", vector_weight: 1, keyword_weight: 1, rerank_model: null, rerank_method: "llm",
  created_at: "2026-11-28T00:00:00Z", updated_at: "2026-11-28T00:00:00Z",
};

const MODELS = {
  data: [{ id: "ollama/nomic-embed-text", provider: "ollama", name: "nomic-embed-text", local: true, context_length: null,
    capabilities: { chat: false, streaming: false, embeddings: true, tools: null, vision: null, thinking: null } }],
  providers: [{ name: "ollama", status: "up", error: null, model_count: 1 }],
};

function doc(overrides: Record<string, unknown> = {}) {
  return {
    id: DOC_ID, knowledge_base_id: KB_ID, title: "guide.md", mime_type: "text/markdown", version: 1, status: "indexed",
    size_bytes: 2048, chunk_count: 2, indexed_at: "2026-11-28T00:00:00Z", error_code: null, error_message: null,
    created_at: "2026-11-28T00:00:00Z", updated_at: "2026-11-28T00:00:00Z", job_id: "j1", job_status: "succeeded",
    job_stage: "storing", job_progress: 100, job_attempts: 1, job_max_attempts: 3, ...overrides,
  };
}

async function mockApi(page: Page) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.3.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/models", (r) => r.fulfill({ json: MODELS }));
  await page.route("**/api/knowledge-bases", (r) =>
    r.request().method() === "GET" ? r.fulfill({ json: { data: [KB] } }) : r.fulfill({ status: 201, json: KB }));
  await page.route(`**/api/knowledge-bases/${KB_ID}`, (r) =>
    r.request().method() === "PATCH" ? r.fulfill({ json: { ...KB, ...r.request().postDataJSON(), documents_requeued: 1 } }) : r.fulfill({ json: KB }));
  await page.route(`**/api/documents/${DOC_ID}`, (r) => r.fulfill({
    json: { ...doc(), versions: [{ version: 1, content_sha256: "ab", size_bytes: 2048, mime_type: "text/markdown", created_at: "2026-11-28T00:00:00Z" }],
      jobs: [{ id: "j1", document_version: 1, status: "succeeded", stage: "storing", progress: 100, attempts: 1, max_attempts: 3,
        error_code: null, error_message: null, created_at: "2026-11-28T00:00:00Z", started_at: null, finished_at: null }] },
  }));
  await page.route(`**/api/documents/${DOC_ID}/chunks**`, (r) => r.fulfill({ json: { data: [
    { chunk_index: 0, content: "Refunds are issued within 30 days.", page_number: null, metadata: { headings: ["Guide", "Refunds"] }, token_count: 8, document_version: 1 },
    { chunk_index: 1, content: "Passwords are hashed with argon2.", page_number: null, metadata: { headings: ["Guide", "Security"] }, token_count: 7, document_version: 1 },
  ] } }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/search`, (r) => r.fulfill({ json: {
    query: "refund", strategy: "hybrid", timings_ms: { embed: 12, vector: 3, keyword: 2 }, rerank_error: null, data: [
      { id: "c1", chunk_index: 0, content: "Refunds are issued within 30 days.", page_number: null, metadata: {}, document_id: DOC_ID,
        title: "guide.md", score: 0.8123, vector_score: 0.71, keyword_score: 0.2, keyword_coverage: 1, vector_rank: 1, keyword_rank: 1 },
    ] } }));
}

test("knowledge page lists knowledge bases and offers only embedding models", async ({ page }) => {
  await mockApi(page);
  await page.goto("/knowledge");
  await expect(page.getByRole("heading", { level: 1, name: "Knowledge Bases" })).toBeVisible();
  await expect(page.getByRole("link", { name: /Product docs/ })).toBeVisible();
  await expect(page.getByLabel("Embedding model")).toHaveValue("ollama/nomic-embed-text");
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("create form validates overlap before calling the API", async ({ page }) => {
  await mockApi(page);
  let posted = false;
  await page.route("**/api/knowledge-bases", (r) => {
    if (r.request().method() === "POST") posted = true;
    return r.fulfill({ json: { data: [KB] } });
  });
  await page.goto("/knowledge");
  await page.getByLabel("Name", { exact: true }).fill("Docs");
  await page.getByLabel("Overlap (chars)").fill("600");
  await page.getByRole("button", { name: "Create knowledge base" }).click();
  await expect(page.getByText(/less than half/)).toBeVisible();
  expect(posted).toBe(false);
});

test("document explorer shows documents, chunks with heading paths, and search results", async ({ page }) => {
  await mockApi(page);
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents`, (r) => r.fulfill({ json: { data: [doc()] } }));
  await page.goto(`/knowledge/${KB_ID}`);
  await expect(page.getByRole("heading", { level: 1, name: "Product docs" })).toBeVisible();
  await page.getByRole("button", { name: /guide\.md/ }).click();
  await expect(page.getByRole("list", { name: "Chunks" })).toContainText("Guide › Refunds");
  await page.getByLabel("Search query").fill("refund");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByRole("list", { name: "Search results" })).toContainText("0.812");
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("upload sends raw bytes and indexing progress is polled until done", async ({ page }) => {
  await mockApi(page);
  let listCalls = 0;
  let uploaded: { filename: string | null; type: string | undefined; bytes: number } | null = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents**`, async (r) => {
    if (r.request().method() === "POST") {
      uploaded = {
        filename: new URL(r.request().url()).searchParams.get("filename"),
        type: r.request().headers()["content-type"],
        bytes: r.request().postDataBuffer()?.length ?? 0,
      };
      return r.fulfill({ status: 202, json: { outcome: "created", document: doc({ status: "pending", job_status: "queued", chunk_count: 0 }) } });
    }
    listCalls += 1;
    const running = doc({ status: "processing", job_status: "running", job_stage: "embedding", job_progress: 60, chunk_count: 0 });
    return r.fulfill({ json: { data: uploaded && listCalls < 4 ? [running] : uploaded ? [doc()] : [] } });
  });
  await page.goto(`/knowledge/${KB_ID}`);
  await expect(page.getByText("No documents yet.")).toBeVisible();
  await page.getByLabel("Choose files to upload").setInputFiles({ name: "guide.md", mimeType: "text/markdown", buffer: Buffer.from("# Guide\n\nhello") });
  await expect(page.getByRole("status")).toContainText("indexing has started");
  expect(uploaded).toEqual({ filename: "guide.md", type: "application/octet-stream", bytes: 14 });
  await expect(page.getByText(/Embedding · 60%/)).toBeVisible();
  await expect(page.getByText("Indexed · 2 chunks")).toBeVisible({ timeout: 10_000 });
});

test("unsupported files are rejected in the browser with a clear message", async ({ page }) => {
  await mockApi(page);
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents**`, (r) => r.fulfill({ json: { data: [] } }));
  await page.goto(`/knowledge/${KB_ID}`);
  // Wait for client data (proves hydration) before choosing a file; otherwise the change can land
  // before React attaches the handler (seen once on a CI mobile run).
  await expect(page.getByText("No documents yet.")).toBeVisible();
  await page.getByLabel("Choose files to upload").setInputFiles({ name: "tool.exe", mimeType: "application/octet-stream", buffer: Buffer.from("MZ") });
  await expect(page.getByText(/tool\.exe: unsupported type/)).toBeVisible();
});

test("real backend path: gateway down is reported on the knowledge page", async ({ page }) => {
  await page.goto("/knowledge");
  await expect(page.getByText(/could not be reached/).first()).toBeVisible();
});

test("search preview sends the chosen strategy and filters and explains matches", async ({ page }) => {
  await mockApi(page);
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents`, (r) => r.fulfill({ json: { data: [doc()] } }));
  let body: Record<string, unknown> | null = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/search`, (r) => {
    body = r.request().postDataJSON() as Record<string, unknown>;
    return r.fulfill({ json: { query: "refund", strategy: "keyword", timings_ms: { keyword: 2 }, rerank_error: null, data: [
      { id: "c1", chunk_index: 0, content: "Refunds are issued within 30 days.", page_number: null, metadata: {}, document_id: DOC_ID,
        title: "guide.md", score: 0.0164, vector_score: null, keyword_score: 0.2, keyword_coverage: 0.5, vector_rank: null, keyword_rank: 1 },
    ] } });
  });
  await page.goto(`/knowledge/${KB_ID}`);
  await expect(page.getByRole("button", { name: /guide\.md/ })).toBeVisible();
  await page.getByLabel("Search strategy").selectOption("keyword");
  await page.getByLabel("Search only in document").selectOption(DOC_ID);
  await page.getByLabel("Only under heading containing").fill("Refunds");
  await page.getByLabel("Search query").fill("refund");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByText("keyword #1 (50% of terms)")).toBeVisible();
  expect(body).toEqual({ query: "refund", k: 5, strategy: "keyword", filters: { document_ids: [DOC_ID], heading: "Refunds" } });
  await expect(page.getByLabel("Search strategy").locator("option[value=hybrid_rerank]")).toBeDisabled(); // no rerank model set
});

test("retrieval settings save, and changing the language asks before re-indexing", async ({ page }) => {
  await mockApi(page);
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents`, (r) => r.fulfill({ json: { data: [doc()] } }));
  let patch: Record<string, unknown> | null = null;
  page.on("request", (req) => { if (req.method() === "PATCH") patch = req.postDataJSON() as Record<string, unknown>; });
  await page.goto(`/knowledge/${KB_ID}`);
  await page.getByText("Retrieval settings").click();
  await page.getByLabel("Keyword weight").fill("2");
  await page.getByLabel("Keyword language").selectOption("simple");
  await expect(page.getByText(/re-indexes every document/)).toBeVisible();
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Saved. Re-indexing 1 document.")).toBeVisible();
  expect(patch).toMatchObject({ keyword_weight: 2, text_search_config: "simple", retrieval_strategy: "hybrid", rerank_model: null });
});

test("turning on the knowledge graph sends the graph model and unlocks the graph strategy", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/models", (r) => r.fulfill({ json: { ...MODELS, data: [...MODELS.data,
    { id: "ollama/qwen3:8b", provider: "ollama", name: "qwen3:8b", local: true, context_length: 40960,
      capabilities: { chat: true, streaming: true, embeddings: false, tools: true, vision: false, thinking: false } }] } }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents`, (r) => r.fulfill({ json: { data: [doc({ graph_status: "partial", graph_chunks_failed: 1 })] } }));
  let patch: Record<string, unknown> | null = null;
  page.on("request", (req) => { if (req.method() === "PATCH") patch = req.postDataJSON() as Record<string, unknown>; });
  await page.goto(`/knowledge/${KB_ID}`);
  await expect(page.getByText("graph partial (1 passage not extracted)")).toBeVisible();
  await page.getByText("Retrieval settings").click();
  const strategy = page.getByLabel("Default strategy");
  await expect(strategy.locator('option[value="graph"]')).toBeDisabled();
  await page.getByLabel("Knowledge graph model").selectOption("ollama/qwen3:8b");
  await strategy.selectOption("graph");
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Saved. Re-indexing 1 document.")).toBeVisible();
  expect(patch).toMatchObject({ graph_model: "ollama/qwen3:8b", retrieval_strategy: "graph" });
});

// a real 2x2 PNG (the image route only serves PNG)
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGP8z8DAwMDAxMDAwMDAAAANHQEDasKb6QAAAABJRU5ErkJggg==", "base64");
const ASSET_ID = "6a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";

test("a scanned document shows its media summary, page image, OCR and table chunks", async ({ page }) => {
  await mockApi(page);
  const scanned = doc({ title: "invoice.pdf", mime_type: "application/pdf",
    media: { ocr_pages: 1, images: 0, tables: 1, ocr_images: 0, described: 0, skipped_images: 0, errors: 0 } });
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents`, (r) => r.fulfill({ json: { data: [scanned] } }));
  await page.route(`**/api/documents/${DOC_ID}`, (r) => r.fulfill({ json: { ...scanned, versions: [], jobs: [] } }));
  await page.route(`**/api/documents/${DOC_ID}/chunks**`, (r) => r.fulfill({ json: { data: [
    { chunk_index: 0, content: "Invoice 4471\nTotal due 980 dollars", page_number: 1, token_count: 8, document_version: 1,
      metadata: { headings: [], kind: "ocr", asset_id: ASSET_ID, ocr_confidence: 93.4, ocr_of: "page" } },
    { chunk_index: 1, content: "| Item | Price |\n| --- | --- |\n| Widget | 12.50 |", page_number: 1, token_count: 9,
      document_version: 1, metadata: { headings: [], kind: "table", table: { columns: ["Item", "Price"], first_row: 1, rows: 1 } } },
  ] } }));
  await page.route(`**/api/documents/${DOC_ID}/assets`, (r) => r.fulfill({ json: { data: [
    { id: ASSET_ID, document_version: 1, kind: "page", page_number: 1, width: 1700, height: 2200, size_bytes: 9000 }] } }));
  let imageRequested = false;
  await page.route(`**/api/documents/${DOC_ID}/assets/${ASSET_ID}`, (r) => {
    imageRequested = true;
    return r.fulfill({ body: PNG, headers: { "Content-Type": "image/png" } });
  });
  await page.goto(`/knowledge/${KB_ID}`);
  await page.getByRole("button", { name: /invoice\.pdf/ }).click();
  await expect(page.getByLabel("Media")).toHaveText("1 scanned page read by OCR · 1 table");
  await expect(page.getByRole("list", { name: "Images" }).getByRole("img", { name: "Scanned page 1" })).toBeVisible();
  await expect.poll(() => imageRequested).toBe(true);
  const chunks = page.getByRole("list", { name: "Chunks" });
  await expect(chunks).toContainText("OCR text · 93% confidence");
  await expect(chunks.getByRole("table").getByRole("columnheader", { name: "Price" })).toBeVisible();
  await expect(chunks.getByRole("cell", { name: "12.50" })).toBeVisible();
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("OCR and image-description settings are sent and only vision models are offered", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/models", (r) => r.fulfill({ json: { ...MODELS, data: [...MODELS.data,
    { id: "ollama/moondream", provider: "ollama", name: "moondream", local: true, context_length: 2048,
      capabilities: { chat: true, streaming: true, embeddings: false, tools: false, vision: true, thinking: false } },
    { id: "ollama/qwen3:8b", provider: "ollama", name: "qwen3:8b", local: true, context_length: 40960,
      capabilities: { chat: true, streaming: true, embeddings: false, tools: true, vision: false, thinking: false } }] } }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents`, (r) => r.fulfill({ json: { data: [] } }));
  let patch: Record<string, unknown> | null = null;
  page.on("request", (req) => { if (req.method() === "PATCH") patch = req.postDataJSON() as Record<string, unknown>; });
  await page.goto(`/knowledge/${KB_ID}`);
  await page.getByText("Retrieval settings").click();
  const vision = page.getByLabel("Vision model for image descriptions");
  await expect(vision.locator("option")).toHaveText(["Off", "Describe with ollama/moondream"]);
  await vision.selectOption("ollama/moondream");
  await page.getByLabel("OCR for scans and images").selectOption("off");
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Saved. Re-indexing 1 document.")).toBeVisible();
  expect(patch).toMatchObject({ vision_model: "ollama/moondream", ocr: "off" });
});
