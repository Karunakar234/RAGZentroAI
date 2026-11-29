import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const TEAM = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const PROJECT = "2a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const PERSON = "3a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const DOC = "4a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";

const KB = {
  id: KB_ID, name: "Org chart", description: null, embedding_model: "ollama/all-minilm", embedding_dimensions: 384,
  chunk_size: 1000, chunk_overlap: 150, document_count: 2, chunk_count: 2, text_search_config: "english",
  retrieval_strategy: "graph", vector_weight: 1, keyword_weight: 1, rerank_model: null, rerank_method: "llm",
  graph_model: "ollama/qwen3:8b", created_at: "2026-11-29T00:00:00Z", updated_at: "2026-11-29T00:00:00Z",
};
const STATS = { graph_model: "ollama/qwen3:8b", entities: 3, relations: 2, communities: 0, documents: { extracted: 2 } };
const ENTITIES = [
  { id: TEAM, name: "Data Platform Team", type: "team", mentions: 2, degree: 2 },
  { id: PROJECT, name: "Project Falcon", type: "project", mentions: 1, degree: 1 },
  { id: PERSON, name: "Priya Nair", type: "person", mentions: 1, degree: 1 },
];
const rel = (id: string, s: [string, string], type: string, t: [string, string]) => ({
  id, type, source_id: s[0], source_name: s[1], target_id: t[0], target_name: t[1],
  evidence: [{ chunk_id: `c-${id}`, document_id: DOC, description: `${s[1]} ${type} ${t[1]}` }],
});
const TEAM_DETAIL = {
  id: TEAM, name: "Data Platform Team", type: "team",
  relations: [rel("r1", [TEAM, "Data Platform Team"], "owns", [PROJECT, "Project Falcon"]),
    rel("r2", [PERSON, "Priya Nair"], "manages", [TEAM, "Data Platform Team"])],
  mentions: [{ chunk_id: "c1", document_id: DOC, title: "teams.md", chunk_index: 0, page_number: null, description: null,
    excerpt: "Priya Nair manages Data Platform Team." }],
};
const PERSON_DETAIL = {
  id: PERSON, name: "Priya Nair", type: "person", relations: [TEAM_DETAIL.relations[1]],
  mentions: [TEAM_DETAIL.mentions[0]],
};
const COMMUNITY = { id: "k1", title: "Payments platform ownership", summary: "Data Platform Team owns Project Falcon.",
  entity_ids: [TEAM, PROJECT, PERSON], chunk_ids: ["c1", "c2"], model: "ollama/qwen3:8b", size: 3, created_at: "" };

async function mockApi(page: Page, kb: Record<string, unknown> = KB, stats: Record<string, unknown> = STATS) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.9.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [kb] } }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/graph`, (r) => r.fulfill({ json: stats }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/graph/entities?**`, (r) => {
    const q = new URL(r.request().url()).searchParams.get("q")?.toLowerCase();
    return r.fulfill({ json: { data: q ? ENTITIES.filter((e) => e.name.toLowerCase().includes(q)) : ENTITIES } });
  });
  await page.route(`**/api/knowledge-bases/${KB_ID}/graph/entities/${TEAM}`, (r) => r.fulfill({ json: TEAM_DETAIL }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/graph/entities/${PERSON}`, (r) => r.fulfill({ json: PERSON_DETAIL }));
}

test("browse entities, their relations with sources, and walk to a neighbour", async ({ page }) => {
  await mockApi(page);
  await page.route(`**/api/knowledge-bases/${KB_ID}/graph/communities`, (r) => r.fulfill({ json: { data: [] } }));
  await page.goto("/graph");
  await expect(page.getByRole("status").first()).toContainText("3 entities · 2 relations · 0 topic summaries");
  await page.getByLabel("Find an entity").fill("data");
  const list = page.getByRole("navigation", { name: "Entities" });
  await expect(list.getByRole("button")).toHaveCount(1);
  await list.getByRole("button", { name: /Data Platform Team/ }).click();

  const panel = page.getByRole("region", { name: "Entity Data Platform Team" });
  await expect(panel.getByRole("img", { name: "Data Platform Team and 2 connected entities" })).toBeVisible();
  const relations = panel.getByRole("region", { name: "Relations" });
  await expect(relations).toContainText("Data Platform Team owns Project Falcon");
  await expect(relations).toContainText("Priya Nair manages Data Platform Team");
  await expect(relations.getByRole("link", { name: "source 1" }).first()).toHaveAttribute("href", `/knowledge/${KB_ID}?doc=${DOC}`);
  await expect(panel.getByRole("region", { name: "Mentions" })).toContainText("teams.md · passage 1");

  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);

  await relations.getByRole("button", { name: "Priya Nair" }).click();
  await expect(page.getByRole("region", { name: "Entity Priya Nair" })).toBeVisible();
});

test("topic summaries can be built and are listed with their sources", async ({ page }) => {
  await mockApi(page);
  let built = false;
  await page.route(`**/api/knowledge-bases/${KB_ID}/graph/communities`, (r) => {
    if (r.request().method() === "POST") {
      built = true;
      return r.fulfill({ json: { built: 1, failed: 1, skipped: 0, data: [COMMUNITY] } });
    }
    return r.fulfill({ json: { data: built ? [COMMUNITY] : [] } });
  });
  await page.goto("/graph");
  const topics = page.getByRole("region", { name: "Topic summaries" });
  await expect(topics).toContainText("None yet.");
  await topics.getByRole("button", { name: "Build" }).click();
  await expect(topics.getByRole("status")).toHaveText("Built 1 topic summary (1 could not be summarized).");
  await expect(topics).toContainText("Payments platform ownership");
  await expect(topics).toContainText("3 entities · from 2 passages");
});

test("a knowledge base without a graph model explains how to turn it on", async ({ page }) => {
  await mockApi(page, { ...KB, graph_model: null, retrieval_strategy: "hybrid" }, { ...STATS, graph_model: null, entities: 0, relations: 0 });
  await page.goto("/graph");
  await expect(page.getByText("The knowledge graph is off", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Open retrieval settings" })).toHaveAttribute("href", `/knowledge/${KB_ID}`);
});

test("chat shows graph facts and the passages behind a topic summary", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/models", (r) => r.fulfill({ json: { data: [{ id: "ollama/qwen3:8b", provider: "ollama", name: "qwen3:8b",
    local: true, context_length: 40960, capabilities: { chat: true, streaming: true, embeddings: false, tools: true, vision: false, thinking: false } }],
  providers: [{ name: "ollama", status: "up", error: null, model_count: 1 }] } }));
  await page.route("**/api/conversations?**", (r) => r.fulfill({ json: { data: [] } }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/documents`, (r) => r.fulfill({ json: { data: [] } }));
  const passage = { source: "S1", chunk_id: "c1", document_id: DOC, document_version: 1, title: "teams.md", chunk_index: 0, page: null,
    headings: [], excerpt: "Priya Nair manages Data Platform Team.", score: 0.03, cited: false, kind: "document",
    graph_facts: ["Priya Nair —manages→ Data Platform Team"], evidence: [] };
  const topic = { ...passage, source: "S2", chunk_id: "", document_id: "", title: "Topic: Payments platform ownership", kind: "topic",
    excerpt: "Data Platform Team owns Project Falcon.", graph_facts: [],
    evidence: [{ chunk_id: "c2", document_id: DOC, title: "projects.md", chunk_index: 0, page: null }] };
  await page.route(`**/api/knowledge-bases/${KB_ID}/chat`, (r) => r.fulfill({
    headers: { "Content-Type": "text/event-stream" },
    body: [
      ["retrieval", { conversation_id: "7c2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f", standalone_query: "q", sources: [passage, topic] }],
      ["start", { model: "ollama/qwen3:8b" }],
      ["delta", { content: "Priya Nair manages it [S1][S2]." }],
      ["done", { status: "complete", citations: [{ ...passage, cited: true }, { ...topic, cited: true }] }],
    ].map(([e, d]) => `event: ${String(e)}\ndata: ${JSON.stringify(d)}\n\n`).join(""),
  }));
  await page.goto("/chat");
  await page.getByLabel("Question", { exact: true }).fill("Who manages the team that owns Project Falcon?");
  await page.getByRole("button", { name: "Send question" }).click();
  await page.getByRole("button", { name: /Source S1/ }).first().click();
  await expect(page.getByRole("list", { name: "Graph facts in S1" })).toContainText("Priya Nair —manages→ Data Platform Team");
  await page.getByRole("button", { name: /Source S2/ }).first().click();
  await expect(page.getByRole("list", { name: "Passages behind S2" }).getByRole("link")).toHaveText("projects.md · passage 1");
});
