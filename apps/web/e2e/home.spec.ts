import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const healthy = {
  status: "up",
  version: "0.1.0",
  checkedAt: new Date().toISOString(),
  components: [
    { name: "api-gateway", status: "up", required: true, latencyMs: null, details: { version: "0.1.0" } },
    { name: "database", status: "up", required: true, latencyMs: 3, details: { pgvector: "0.8.0" } },
    { name: "ai-engine", status: "up", required: false, latencyMs: 12, details: { reported: "up" } },
  ],
};

test("home page renders the brand, roadmap and foundation cards", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveTitle(/RAGZentro AI/);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Unlimited AI Intelligence");
  await expect(page.getByText("Release 16 of 20")).toBeVisible();
  await expect(page.getByText("PostgreSQL + pgvector").first()).toBeVisible();
});

test("real backend path: gateway unreachable is reported, not hidden", async ({ page }) => {
  await page.goto("/");
  const status = page.locator("li", { hasText: "API Gateway (Spring Boot)" });
  await expect(status.getByText("Unavailable")).toBeVisible();
  await expect(status.getByText(/error: unreachable/)).toBeVisible();
});

test("healthy platform renders every component as operational", async ({ page }) => {
  await page.route("**/api/health", (route) => route.fulfill({ json: healthy }));
  await page.goto("/");
  for (const name of ["API Gateway (Spring Boot)", "PostgreSQL + pgvector", "AI Engine (FastAPI)"]) {
    await expect(page.locator("li", { hasText: name }).getByText("Operational")).toBeVisible();
  }
});

test("theme toggle switches between dark and light and remembers the choice", async ({ page, isMobile }) => {
  test.skip(isMobile, "same component on mobile");
  await page.goto("/");
  const html = page.locator("html");
  await expect(html).toHaveClass(/dark/);
  await page.getByRole("button", { name: "Switch to light mode" }).click();
  await expect(html).not.toHaveClass(/dark/);
  await page.reload();
  await expect(html).not.toHaveClass(/dark/);
});

test("sidebar collapses and planned modules are not navigable", async ({ page, isMobile }) => {
  test.skip(isMobile, "sidebar is hidden on small screens");
  await page.goto("/");
  const nav = page.getByRole("complementary", { name: "Primary" });
  await expect(nav.getByRole("link", { name: "Home" })).toHaveAttribute("aria-current", "page");
  await expect(nav.getByRole("link", { name: "Evaluation Studio" })).toHaveCount(0);
  await page.getByRole("button", { name: "Collapse sidebar" }).click();
  await expect(page.getByRole("button", { name: "Expand sidebar" })).toBeVisible();
});

test("security headers are sent", async ({ request }) => {
  const res = await request.get("/");
  expect(res.headers()["x-frame-options"]).toBe("DENY");
  expect(res.headers()["x-content-type-options"]).toBe("nosniff");
  expect(res.headers()["x-powered-by"]).toBeUndefined();
});

for (const theme of ["dark", "light"] as const) {
  test(`no serious accessibility violations (${theme})`, async ({ page }) => {
    await page.route("**/api/health", (route) => route.fulfill({ json: healthy }));
    await page.goto("/");
    if (theme === "light") await page.evaluate(() => document.documentElement.classList.remove("dark"));
    await expect(page.getByText("Operational").first()).toBeVisible();
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious.map((v) => `${v.id}: ${v.nodes.length} node(s)`)).toEqual([]);
  });
}

test("PWA manifest and icon are served", async ({ request }) => {
  const manifest = await (await request.get("/manifest.webmanifest")).json();
  expect(manifest.name).toBe("RAGZentro AI");
  for (const icon of manifest.icons as { src: string }[]) {
    expect((await request.get(icon.src)).status(), icon.src).toBe(200);
  }
});
