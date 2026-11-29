import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const KB_ID = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
const SOURCE_ID = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const TABLE_ID = "2a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const KB = {
  id: KB_ID, name: "Sales", description: null, embedding_model: "ollama/all-minilm", embedding_dimensions: 384,
  chunk_size: 1000, chunk_overlap: 150, document_count: 0, chunk_count: 0, text_search_config: "english",
  retrieval_strategy: "hybrid", vector_weight: 1, keyword_weight: 1, rerank_model: null, rerank_method: "llm",
  graph_model: null, created_at: "2026-11-29T00:00:00Z", updated_at: "2026-11-29T00:00:00Z",
};
const table = (allowedRep: boolean, enabled = true) => ({
  id: TABLE_ID, source_id: SOURCE_ID, sql_name: "sales", original_name: "Sales", enabled, row_count: 3, created_at: "",
  columns: [
    { name: "region", original: "Region", type: "text", allowed: true },
    { name: "amount", original: "Amount", type: "real", allowed: true },
    { name: "rep", original: "Rep", type: "text", allowed: allowedRep },
  ],
});
const source = (allowedRep = true) => ({
  id: SOURCE_ID, knowledge_base_id: KB_ID, name: "Sales.csv", kind: "upload", connection_hint: null, status: "ready",
  error_code: null, error_message: null, synced_at: null, created_at: "", updated_at: "", tables: [table(allowedRep)],
});

async function mockApi(page: Page, sources: () => unknown[]) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.11.0", checkedAt: new Date().toISOString(), components: [] } }));
  await page.route("**/api/knowledge-bases", (r) => r.fulfill({ json: { data: [KB] } }));
  await page.route(`**/api/knowledge-bases/${KB_ID}/data-sources`, (r) => r.fulfill({ json: { data: sources() } }));
}

test("upload a spreadsheet, hide a column and run a query with its SQL shown", async ({ page }) => {
  let list: unknown[] = [];
  let rep = true;
  await mockApi(page, () => list);
  let uploaded = "";
  await page.route(`**/api/knowledge-bases/${KB_ID}/data-sources/upload?**`, (r) => {
    uploaded = new URL(r.request().url()).searchParams.get("filename") ?? "";
    list = [source()];
    return r.fulfill({ status: 201, json: source() });
  });
  let patched: unknown = null;
  await page.route(`**/api/data-tables/${TABLE_ID}`, (r) => {
    patched = r.request().postDataJSON();
    rep = false;
    list = [source(rep)];
    return r.fulfill({ json: table(rep) });
  });
  let ran: unknown = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/data-query`, (r) => {
    ran = r.request().postDataJSON();
    return r.fulfill({ json: { sql: "SELECT region, sum(amount) AS total FROM sales GROUP BY region", columns: ["region", "total"],
      rows: [["west", 20], ["east", 3]], row_count: 2, truncated: false, elapsed_ms: 1, tables: ["sales"] } });
  });

  await page.goto("/databases");
  await expect(page.getByRole("status").first()).toHaveText("No tables yet.");
  await page.getByLabel("Data file").setInputFiles({ name: "Sales.csv", mimeType: "text/csv", buffer: Buffer.from("Region,Amount,Rep\nwest,10,Ana\n") });
  await expect(page.getByText("Added Sales.csv: sales (3 rows).")).toBeVisible();
  expect(uploaded).toBe("Sales.csv");
  const card = page.getByLabel("Data source Sales.csv");
  await expect(card).toContainText("all 3 columns visible");

  await card.getByRole("button", { name: /rep/ }).click();
  expect(patched).toEqual({ columns: { rep: false } });
  await expect(card).toContainText("2 of 3 columns visible");
  await expect(card.getByRole("button", { name: /rep/ })).toHaveAttribute("aria-pressed", "false");

  await page.getByLabel("SQL", { exact: true }).fill("SELECT region, sum(amount) AS total FROM sales GROUP BY region");
  await page.getByRole("button", { name: "Run" }).click();
  const result = page.getByLabel("Query result");
  await expect(result).toContainText("2 rows in 1 ms · from sales");
  await expect(result.getByLabel("SQL that ran")).toHaveText("SELECT region, sum(amount) AS total FROM sales GROUP BY region");
  await expect(result.getByRole("cell", { name: "west" })).toBeVisible();
  expect(ran).toEqual({ sql: "SELECT region, sum(amount) AS total FROM sales GROUP BY region" });

  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
});

test("connect PostgreSQL: pick columns, import, and the password is never echoed", async ({ page }) => {
  let list: unknown[] = [];
  await mockApi(page, () => list);
  await page.route(`**/api/knowledge-bases/${KB_ID}/data-sources/postgres/discover`, (r) => r.fulfill({ json: {
    connection_hint: "ro@db.example:5432/shop",
    tables: [{ schema: "shop", table: "orders", columns: [{ name: "id", type: "integer" }, { name: "card_number", type: "text" }] }],
  } }));
  let imported: Record<string, unknown> | null = null;
  await page.route(`**/api/knowledge-bases/${KB_ID}/data-sources/postgres`, (r) => {
    imported = r.request().postDataJSON() as Record<string, unknown>;
    const s = { ...source(), name: "Shop", kind: "postgres", connection_hint: "ro@db.example:5432/shop", synced_at: "2026-11-29T10:00:00Z",
      tables: [{ ...table(true), sql_name: "orders", original_name: "shop.orders", columns: [table(true).columns[0]] }] };
    list = [s];
    return r.fulfill({ status: 201, json: s });
  });

  await page.goto("/databases");
  await page.getByLabel("Connection string").fill("postgresql://ro:s3cret@db.example:5432/shop");
  await expect(page.getByText("postgresql://ro:•••@db.example:5432/shop")).toBeVisible();
  await page.getByRole("button", { name: "Show tables" }).click();
  await page.getByRole("checkbox", { name: "id integer" }).check();
  await page.getByLabel("Source name").fill("Shop");
  await page.getByRole("button", { name: "Import 1 table" }).click();
  await expect(page.getByText("Imported 1 table from ro@db.example:5432/shop.")).toBeVisible();
  expect(imported).toEqual({ name: "Shop", connection: "postgresql://ro:s3cret@db.example:5432/shop",
    tables: [{ schema: "shop", table: "orders", columns: ["id"] }] });
  await expect(page.getByLabel("Connection string")).toHaveValue("");
  await expect(page.getByLabel("Data source Shop")).toContainText("PostgreSQL snapshot");
  await expect(page.locator("body")).not.toContainText("s3cret");
});
