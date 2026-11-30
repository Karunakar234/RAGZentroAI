import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const SERVER_ID = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const TOOL_ID = "2a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const tool = (readOnly: boolean) => ({
  id: TOOL_ID, server_id: SERVER_ID, name: "order_status", description: "Look up an order.", annotations: { readOnlyHint: true },
  input_schema: { type: "object", properties: { order_id: { type: "string" } }, required: ["order_id"] }, enabled: true, read_only: readOnly,
});
const server = (readOnly: boolean) => ({
  id: SERVER_ID, name: "orders", transport: "http", url: "https://mcp.example.com/mcp", command_key: null, token_hint: "…n123",
  enabled: true, status: "ok", error_code: null, error_message: null, protocol_version: "2026-07-28",
  server_info: { name: "orders-server", version: "1.2" }, tools_synced_at: "2026-11-29T00:00:00Z", tools: [tool(readOnly)],
});

async function health(page: Page) {
  await page.route("**/api/health", (r) => r.fulfill({ json: { status: "up", version: "0.12.0", checkedAt: new Date().toISOString(), components: [] } }));
}

test("connect a remote MCP server; its tools ask first until marked read-only", async ({ page }) => {
  await health(page);
  let list: unknown[] = [];
  let readOnly = false;
  await page.route("**/api/mcp-servers", (r) => {
    if (r.request().method() === "POST") {
      const body = r.request().postDataJSON() as Record<string, unknown>;
      expect(body).toEqual({ name: "orders", transport: "http", url: "https://mcp.example.com/mcp", token: "tok-secret-n123" });
      list = [server(false)];
      return r.fulfill({ status: 201, json: server(false) });
    }
    return r.fulfill({ json: { data: list, local_servers: [] } });
  });
  let patched: unknown = null;
  await page.route(`**/api/mcp-tools/${TOOL_ID}`, (r) => {
    patched = r.request().postDataJSON();
    readOnly = true;
    list = [server(readOnly)];
    return r.fulfill({ json: tool(true) });
  });

  await page.goto("/mcp");
  await expect(page.getByRole("status").first()).toHaveText("No MCP servers yet.");
  await page.getByLabel("Name").fill("orders");
  await page.getByLabel("Server URL").fill("https://mcp.example.com/mcp");
  await page.getByLabel(/Bearer token/).fill("tok-secret-n123");
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByText(/Connected orders: 1 tool\./)).toBeVisible();
  const row = page.getByLabel("Tool order_status");
  await expect(row).toContainText("asks first");
  await expect(row).toContainText("server says read-only");
  await expect(row).toContainText("mcp_orders_order_status(order_id: string)");
  await expect(page.getByLabel("MCP server orders")).toContainText("token …n123");
  await expect(page.locator("body")).not.toContainText("tok-secret");

  page.once("dialog", (d) => d.accept());
  await row.getByLabel("Read-only").click();
  await expect(row).toContainText("runs freely");
  expect(patched).toEqual({ read_only: true });
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
});

