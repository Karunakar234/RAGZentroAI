import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const CONV_ID = "7c2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const DOC_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";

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
const SOURCE = {
  source: "S1", chunk_id: "c1", document_id: DOC_ID, document_version: 1, title: "policies.md", chunk_index: 0, page: null,
  headings: ["Store policies", "Refunds"], excerpt: "Refund requests must be submitted within thirty days of purchase.", score: 0.71, cited: false,
};

function sse(events: [string, unknown][]): string {
  return events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
}

async function mockApi(page: Page, conversations: unknown[] = []) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.4.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/models", (r) => r.fulfill({ json: MODELS }));
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [KB] } }));
  await page.route("**/api/conversations?**", (r) => r.fulfill({ json: { data: conversations } }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents`, (r) => r.fulfill({ json: { data: [] } }));
}

test("grounded answer streams with clickable citations and the request carries the chosen model", async ({ page }) => {
  await mockApi(page);
  let sent: Record<string, unknown> | null = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => {
    sent = r.request().postDataJSON() as Record<string, unknown>;
    return r.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: sse([
        ["retrieval", { conversation_id: CONV_ID, user_message_id: "u1", standalone_query: "refund window?", sources: [SOURCE] }],
        ["start", { model: "ollama/qwen3:8b", provider: "ollama", attempts: [] }],
        ["delta", { content: "Refunds must be requested " }],
        ["delta", { content: "within thirty days [S1]." }],
        ["done", { status: "complete", citations: [{ ...SOURCE, cited: true }], message_id: "m1", model_called: true }],
      ]),
    });
  });
  await page.goto("/chat");
  await expect(page.getByLabel("Knowledge base")).toHaveValue(KB_ID);
  await page.getByLabel("Question", { exact: true }).fill("What is the refund window?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByRole("list", { name: "Conversation" })).toContainText("Refunds must be requested within thirty days");
  expect(sent).toEqual({ message: "What is the refund window?", model: "ollama/qwen3:8b", conversation_id: null, routing: "auto",
    corrective: "auto", verify: "lexical" });
  const cite = page.getByRole("button", { name: /Source S1: policies\.md · Store policies › Refunds/ });
  await cite.click();
  await expect(page.getByText("Refund requests must be submitted within thirty days of purchase.").first()).toBeVisible();
  await expect(page.getByRole("link", { name: "Open in Document Explorer" }).first())
    .toHaveAttribute("href", `/knowledge/${KB_ID}?doc=${DOC_ID}`);
  await expect(page.getByText("1 cited · 1 retrieved source")).toBeVisible();
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("insufficient evidence is shown as such, not as an answer with sources", async ({ page }) => {
  await mockApi(page);
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => r.fulfill({
    headers: { "Content-Type": "text/event-stream" },
    body: sse([
      ["retrieval", { conversation_id: CONV_ID, user_message_id: "u1", standalone_query: "mona lisa", sources: [] }],
      ["delta", { content: "I couldn't find enough information in this knowledge base to answer that." }],
      ["done", { status: "insufficient_evidence", citations: [], message_id: "m1", model_called: false }],
    ]),
  }));
  await page.goto("/chat");
  await page.getByLabel("Question", { exact: true }).fill("Who painted the Mona Lisa?");
  await page.getByLabel("Question", { exact: true }).press("Enter");
  await expect(page.getByText("Not enough evidence")).toBeVisible();
  await expect(page.getByText(/retrieved source/)).toHaveCount(0);
});

test("a follow-up sends the conversation id and stored conversations can be reopened", async ({ page }) => {
  await mockApi(page, [{ id: CONV_ID, knowledge_base_id: KB_ID, title: "Refund window", model: "ollama/qwen3:8b", message_count: 2,
    created_at: "2026-11-28T00:00:00Z", updated_at: "2026-11-28T00:00:00Z" }]);
  await page.route(`**/api/conversations/${CONV_ID}`, (r) => r.fulfill({ json: {
    id: CONV_ID, knowledge_base_id: KB_ID, title: "Refund window", model: "ollama/qwen3:8b", message_count: 2,
    created_at: "2026-11-28T00:00:00Z", updated_at: "2026-11-28T00:00:00Z",
    messages: [
      { id: "1", role: "user", content: "What is the refund window?", standalone_query: null, citations: [], status: "complete", model: null, error_code: null, created_at: "2026-11-28T00:00:00Z" },
      { id: "2", role: "assistant", content: "Thirty days [S1].", standalone_query: "What is the refund window?", citations: [{ ...SOURCE, cited: true }], status: "complete", model: "ollama/qwen3:8b", error_code: null, created_at: "2026-11-28T00:00:01Z" },
    ] } }));
  let sent: Record<string, unknown> | null = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => {
    sent = r.request().postDataJSON() as Record<string, unknown>;
    return r.fulfill({ headers: { "Content-Type": "text/event-stream" }, body: sse([
      ["retrieval", { conversation_id: CONV_ID, user_message_id: "u2", standalone_query: "Do refunds go back to the original card?", sources: [SOURCE] }],
      ["delta", { content: "Yes [S1]." }],
      ["done", { status: "complete", citations: [{ ...SOURCE, cited: true }], message_id: "m2", model_called: true }],
    ]) });
  });
  await page.goto("/chat");
  await page.getByRole("button", { name: "Refund window", exact: true }).click();
  await expect(page.getByRole("list", { name: "Conversation" })).toContainText("Thirty days");
  await page.getByLabel("Question", { exact: true }).fill("and to which card?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Searched for: “Do refunds go back to the original card?”")).toBeVisible();
  expect(sent).toMatchObject({ message: "and to which card?", conversation_id: CONV_ID });
});

test("model errors are reported in the turn", async ({ page }) => {
  await mockApi(page);
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => r.fulfill({ headers: { "Content-Type": "text/event-stream" }, body: sse([
    ["retrieval", { conversation_id: CONV_ID, user_message_id: "u1", standalone_query: "x", sources: [SOURCE] }],
    ["error", { code: "provider_unavailable", message: "down", partial: false, message_id: "m1" }],
  ]) }));
  await page.goto("/chat");
  await page.getByLabel("Question", { exact: true }).fill("refund?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText(/could not be reached/)).toBeVisible();
});

test("real backend path: gateway down is reported on the chat page", async ({ page }) => {
  await page.goto("/chat");
  await expect(page.getByText(/could not be reached/).first()).toBeVisible();
});

test("chat sends a chosen retrieval strategy", async ({ page }) => {
  await mockApi(page);
  let sent: Record<string, unknown> | null = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => {
    sent = r.request().postDataJSON() as Record<string, unknown>;
    return r.fulfill({ headers: { "Content-Type": "text/event-stream" }, body: sse([
      ["retrieval", { conversation_id: CONV_ID, user_message_id: "u1", standalone_query: "x", sources: [], strategy: "keyword" }],
      ["delta", { content: "I couldn't find enough information in this knowledge base to answer that." }],
      ["done", { status: "insufficient_evidence", citations: [], message_id: "m1", model_called: false }],
    ]) });
  });
  await page.goto("/chat");
  await page.getByText("Retrieval", { exact: true }).click();
  await page.getByLabel("Strategy").selectOption("keyword");
  await page.getByLabel("Question", { exact: true }).fill("refund?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Not enough evidence")).toBeVisible();
  expect(sent).toMatchObject({ message: "refund?", strategy: "keyword" });
});

test("routing plan is shown and extra knowledge bases and routing mode are sent", async ({ page }) => {
  await mockApi(page);
  const HR = { ...KB, id: "9c2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f", name: "HR handbook" };
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [KB, HR] } }));
  let sent: Record<string, unknown> | null = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => {
    sent = r.request().postDataJSON() as Record<string, unknown>;
    return r.fulfill({ headers: { "Content-Type": "text/event-stream" }, body: sse([
      ["retrieval", { conversation_id: CONV_ID, user_message_id: "u1", standalone_query: "q",
        plan: { intent: "multi_part", mode: "decompose", queries: ["refund window and parental leave?", "refund window?", "parental leave?"],
          sub_questions: ["refund window?", "parental leave?"], strategy: null, keyword_weight: null, reason: "2 questions in one message", source: "model" },
        sources: [{ ...SOURCE, knowledge_base_name: "HR handbook", title: "leave.md" }] }],
      ["delta", { content: "Sixteen weeks [S1]." }],
      ["done", { status: "complete", citations: [{ ...SOURCE, cited: true }], message_id: "m1", model_called: true }],
    ]) });
  });
  await page.goto("/chat");
  await page.getByText("Retrieval", { exact: true }).click();
  await page.getByLabel("Query routing").selectOption("expand");
  await page.getByRole("checkbox", { name: "HR handbook" }).check();
  await page.getByLabel("Question", { exact: true }).fill("refund window and parental leave?");
  await page.getByRole("button", { name: "Send question" }).click();
  await page.getByText(/Plan: Multi-part question · split into 2 sub-questions · planned by the model/).click();
  await expect(page.getByRole("list", { name: "Searches run" })).toContainText("parental leave?");
  await expect(page.getByRole("button", { name: /Source S1: HR handbook \/ leave\.md/ })).toBeVisible();
  expect(sent).toMatchObject({ routing: "expand", knowledge_base_ids: [HR.id] });
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("corrective checks, verification flags and web answers are shown", async ({ page }) => {
  await mockApi(page);
  let sent: Record<string, unknown> | null = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => {
    sent = r.request().postDataJSON() as Record<string, unknown>;
    return r.fulfill({ headers: { "Content-Type": "text/event-stream" }, body: sse([
      ["retrieval", { conversation_id: CONV_ID, user_message_id: "u1", standalone_query: "q", sources: [
        { ...SOURCE, source: "W1", kind: "web", url: "https://en.wikipedia.org/wiki/Mona_Lisa", title: "Mona Lisa - Wikipedia",
          grade: "web result (not from your documents)", excerpt: "Painted by Leonardo da Vinci." }],
        corrective: { mode: "auto", attempts: [{ attempt: 1, queries: ["mona lisa painter"], found: 0 }], uncovered: [],
          dropped: [{ title: "policies.md", chunk_index: 0, reason: "judged irrelevant by the model" }], web: { used: true, results: 1 }, model_calls: 2 } }],
      ["delta", { content: "Leonardo da Vinci painted it [W1]. He also invented the telephone." }],
      ["done", { status: "complete", citations: [], message_id: "m1", model_called: true, used_web: true,
        verification: { method: "lexical", checked: 1, supported: 1, claims: [],
          unsupported: [{ sentence: "He also invented the telephone.", sources: [], support: null, verdict: "uncited", by: "lexical" }] } }],
    ]) });
  });
  await page.goto("/chat");
  await page.getByText("Retrieval", { exact: true }).click();
  await page.getByLabel("Search the web when documents have no answer").check();
  await page.getByLabel("Verify answers").selectOption("model");
  await page.getByLabel("Question", { exact: true }).fill("Who painted the Mona Lisa?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("This answer uses web search results, not your documents.")).toBeVisible();
  await expect(page.getByText("1 statement not clearly supported by the cited sources")).toBeVisible();
  await expect(page.getByRole("list", { name: "Unsupported statements" })).toContainText("He also invented the telephone.");
  await expect(page.getByText(/Checks: 1 irrelevant passage dropped · retry 1 found nothing · 1 web result used/)).toBeVisible();
  await page.getByRole("button", { name: /Source W1/ }).click();
  await expect(page.getByRole("link", { name: "https://en.wikipedia.org/wiki/Mona_Lisa" }).first()).toHaveAttribute("rel", /noopener/);
  expect(sent).toMatchObject({ web_fallback: true, verify: "model", corrective: "auto" });
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("sources read by OCR or described by a model are labelled and show their image", async ({ page }) => {
  await mockApi(page);
  const ASSET = "6a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
  await page.route(`**/api/documents/${DOC_ID}/assets/${ASSET}`, (r) => r.fulfill({
    body: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGP8z8DAwMDAxMDAwMDAAAANHQEDasKb6QAAAABJRU5ErkJggg==", "base64"),
    headers: { "Content-Type": "image/png" } }));
  const described = { ...SOURCE, source: "S1", title: "chart.png", excerpt: "A bar chart; Q3 is the tallest bar.",
    modality: "image_description", asset_id: ASSET, described_by: "ollama/moondream" };
  const ocrd = { ...SOURCE, source: "S2", title: "sign.png", excerpt: "Visitor parking is on level B2", modality: "ocr", asset_id: ASSET };
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => r.fulfill({
    headers: { "Content-Type": "text/event-stream" },
    body: sse([
      ["retrieval", { conversation_id: CONV_ID, user_message_id: "u1", standalone_query: "q", sources: [described, ocrd] }],
      ["start", { model: "ollama/qwen3:8b", provider: "ollama", attempts: [] }],
      ["delta", { content: "According to a description of the chart, Q3 is tallest [S1]. Parking is on B2 [S2]." }],
      ["done", { status: "complete", citations: [{ ...described, cited: true }, { ...ocrd, cited: true }], message_id: "m1", model_called: true }],
    ]),
  }));
  await page.goto("/chat");
  await page.getByLabel("Question", { exact: true }).fill("Which quarter was best, and where do visitors park?");
  await page.getByRole("button", { name: "Send question" }).click();
  await page.getByRole("button", { name: /Source S1/ }).first().click();
  await expect(page.getByText("Generated image description by ollama/moondream").first()).toBeVisible();
  await expect(page.getByRole("img", { name: "Image behind S1" }).first()).toBeVisible();
  await page.getByRole("button", { name: /Source S2/ }).first().click();
  await expect(page.getByText("OCR text", { exact: true }).first()).toBeVisible();
});

test("a query result is cited with its SQL and links to the Database Explorer", async ({ page }) => {
  await mockApi(page);
  const data = { source: "D1", chunk_id: "", document_id: "", document_version: 0, title: "Query result: sales", chunk_index: 0,
    page: null, headings: [], excerpt: "| region | total |\n| --- | --- |\n| west | 20.0 |\n| east | 3.0 |", score: 1, cited: true,
    kind: "data", sql: "SELECT region, sum(amount) AS total FROM sales GROUP BY region", knowledge_base_id: KB_ID };
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => r.fulfill({
    headers: { "Content-Type": "text/event-stream" },
    body: sse([
      ["retrieval", { conversation_id: CONV_ID, user_message_id: "u1", standalone_query: "q", sources: [data] }],
      ["start", { model: "ollama/qwen3:8b", provider: "ollama", attempts: [] }],
      ["delta", { content: "West sold the most [D1]." }],
      ["done", { status: "complete", citations: [data], message_id: "m1", model_called: true }],
    ]),
  }));
  await page.goto("/chat");
  await page.getByLabel("Question", { exact: true }).fill("Which region sold the most?");
  await page.getByRole("button", { name: "Send question" }).click();
  await page.getByRole("button", { name: /Source D1/ }).click();
  await expect(page.getByLabel("SQL behind D1").first()).toHaveText("SELECT region, sum(amount) AS total FROM sales GROUP BY region");
  await expect(page.getByRole("cell", { name: "west" }).first()).toBeVisible();
  await expect(page.getByRole("link", { name: "Open in Database Explorer" }).first()).toHaveAttribute("href", `/databases?kb=${KB_ID}`);
});

test("an answer shows which memories about the user it used", async ({ page }) => {
  await mockApi(page);
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => r.fulfill({
    headers: { "Content-Type": "text/event-stream" },
    body: sse([
      ["retrieval", { conversation_id: CONV_ID, user_message_id: "u1", standalone_query: "q", sources: [SOURCE] }],
      ["start", { model: "ollama/qwen3:8b", provider: "ollama", attempts: [] }],
      ["delta", { content: "Os reembolsos levam trinta dias [S1]." }],
      ["done", { status: "complete", citations: [{ ...SOURCE, cited: true }], message_id: "m1", model_called: true,
        memories_used: [{ ref: "M1", id: "m-1", kind: "fact", category: "preference", content: "User prefers answers in Portuguese" }] }],
    ]),
  }));
  await page.goto("/chat");
  await page.getByLabel("Question", { exact: true }).fill("Refund window?");
  await page.getByRole("button", { name: "Send question" }).click();
  await page.locator("summary", { hasText: "Used 1 memory about you" }).click({ position: { x: 4, y: 4 } });
  await expect(page.getByRole("list", { name: "Memories used" })).toContainText("User prefers answers in Portuguese");
});
