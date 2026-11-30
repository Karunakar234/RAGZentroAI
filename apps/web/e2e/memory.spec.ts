import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const ID = "4a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const mem = (content: string, id = ID) => ({
  id, kind: "fact", category: "preference", content, status: "active", replaces: null, source_kind: "message",
  source_id: null, use_count: 2, last_used_at: null, created_at: "2026-11-29T00:00:00Z", updated_at: "2026-11-29T00:00:00Z",
});

test("browse, edit, delete and pause memories", async ({ page }) => {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.13.0", checkedAt: new Date().toISOString(), components: [] } }));
  let list = [mem("User prefers answers in Portuguese")];
  let settings = { paused: false, recall: true };
  const sent: unknown[] = [];
  await page.route("**/api/memories?**", (r) => r.fulfill({ json: { data: list, settings } }));
  await page.route("**/api/memories", (r) => {
    if (r.request().method() === "DELETE") { list = []; return r.fulfill({ json: { deleted: 1 } }); }
    return r.fulfill({ json: { data: list, settings } });
  });
  await page.route(`**/api/memories/${ID}`, (r) => {
    sent.push([r.request().method(), r.request().postDataJSON()]);
    if (r.request().method() === "PATCH") { list = [mem("User prefers answers in English", "5a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d")]; return r.fulfill({ json: list[0] }); }
    list = []; return r.fulfill({ status: 204 });
  });
  await page.route("**/api/memory-settings", (r) => {
    settings = { ...settings, ...(r.request().postDataJSON() as object) };
    return r.fulfill({ json: settings });
  });

  await page.goto("/memory");
  await expect(page.getByRole("status").first()).toContainText("On: facts you state");
  const row = page.getByLabel("Memory: User prefers answers in Portuguese");
  await expect(row).toContainText("from your message · used 2 times");
  await row.getByRole("button", { name: /^Edit/ }).click();
  await page.getByLabel("Memory text").fill("User prefers answers in English");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByLabel("Memory: User prefers answers in English")).toBeVisible();
  expect(sent[0]).toEqual(["PATCH", { content: "User prefers answers in English" }]);

  await page.getByLabel("Remember new facts").click();
  await expect(page.getByRole("status").first()).toContainText("Paused");
  await expect(page.getByRole("link", { name: /Export/ })).toHaveAttribute("href", "/api/memories/export");
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);

  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Delete all" }).click();
  await expect(page.getByText("Nothing remembered yet.")).toBeVisible();
});
