import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const CON_ID = "3a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const KB = {
  id: KB_ID, name: "Handbook", description: null, embedding_model: "ollama/all-minilm", embedding_dimensions: 384,
  chunk_size: 1000, chunk_overlap: 150, document_count: 0, chunk_count: 0, text_search_config: "english",
  retrieval_strategy: "hybrid", vector_weight: 1, keyword_weight: 1, rerank_model: null, rerank_method: "llm",
  created_at: "", updated_at: "",
};

test("add a GitHub connector, see its sync result and items; the token is never shown", async ({ page }) => {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.12.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [KB] } }));
  await page.route("**/api/connector-options", (r) => r.fulfill({ json: { folder_roots: [], kinds: ["web", "github", "folder"] } }));
  let list: unknown[] = [];
  let created: Record<string, unknown> | null = null;
  const connector = {
    id: CON_ID, knowledge_base_id: KB_ID, name: "Handbook repo", kind: "github",
    config: { repository: "acme/handbook", branch: null, path_prefix: "docs/" }, credential_hint: "…n123", status: "ok",
    last_sync_at: "2026-11-29T10:00:00Z", items: 2,
    last_sync: { id: "s1", status: "succeeded", counts: { added: 2, updated: 0, unchanged: 0, deleted: 0, skipped: 0, failed: 1 },
      error_code: null, error_message: null, started_at: "2026-11-29T10:00:00Z", finished_at: "2026-11-29T10:00:05Z" },
  };
  await page.route(`**/api/knowledge-bases/${KB_ID}/connectors`, (r) => {
    if (r.request().method() === "POST") {
      created = r.request().postDataJSON() as Record<string, unknown>;
      list = [connector];
      return r.fulfill({ status: 201, json: connector });
    }
    return r.fulfill({ json: { data: list } });
  });
  let synced = 0;
  await page.route(`**/api/connectors/${CON_ID}/sync`, (r) => { synced += 1; return r.fulfill({ status: 202, json: { id: "s1", status: "running" } }); });
  await page.route(`**/api/connectors/${CON_ID}/items?**`, (r) => r.fulfill({ json: { data: [
    { external_id: "github://acme/handbook/docs/guide.md", document_id: "d1", status: "synced", detail: null, seen_at: "" },
    { external_id: "github://acme/handbook/docs/big.pdf", document_id: null, status: "failed", detail: "The file is larger than the item size limit.", seen_at: "" },
  ] } }));

  await page.goto("/connectors");
  await expect(page.getByRole("status").first()).toHaveText("No connectors yet.");
  await page.getByLabel("Kind").selectOption("github");
  await expect(page.getByLabel("Kind").locator("option", { hasText: "none shared" })).toHaveCount(1);
  await page.getByLabel("Name").fill("Handbook repo");
  await page.getByLabel("Repository", { exact: true }).fill("acme/handbook");
  await page.getByLabel("Folder", { exact: true }).fill("docs/");
  await page.getByLabel(/Read-only token/).fill("ghp_secret_n123");
  await page.getByRole("button", { name: "Add and sync" }).click();
  await expect(page.getByText("Added Handbook repo; the first sync has started.")).toBeVisible();
  expect(created).toEqual({ name: "Handbook repo", kind: "github", config: { repository: "acme/handbook", path_prefix: "docs/" },
    credential: "ghp_secret_n123" });
  expect(synced).toBe(1);
  const card = page.getByLabel("Connector Handbook repo");
  await expect(card).toContainText("2 documents · last sync succeeded");
  await expect(card).toContainText("2 added · 1 failed");
  await expect(card).toContainText("acme/handbook / docs/ · token …n123");
  await card.getByRole("button", { name: "Show items" }).click();
  await expect(card.getByLabel("Items of Handbook repo")).toContainText("The file is larger than the item size limit.");
  await expect(page.locator("body")).not.toContainText("ghp_secret");
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
});
