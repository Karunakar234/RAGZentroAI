import { describe, expect, it } from "vitest";

import { buildConfig, type Connector, describeCounts, lines, sourceLabel } from "@/lib/connectors";
import { agentToolName, describeServer, type McpServer, type McpTool, paramsLabel, SERVER_NAME, toolPolicy } from "@/lib/mcp";

const tool = (over: Partial<McpTool> = {}): McpTool => ({
  id: "t", server_id: "s", name: "order_status", description: "", annotations: {}, enabled: true, read_only: false,
  input_schema: { properties: { order_id: { type: "string" }, verbose: { type: ["boolean", "null"] } }, required: ["order_id"] },
  ...over,
});

describe("mcp helpers", () => {
  it("names tools as the agent sees them", () => {
    expect(agentToolName("crm", "Create Ticket!")).toBe("mcp_crm_create_ticket");
    expect(SERVER_NAME.test("crm_2")).toBe(true);
    expect(SERVER_NAME.test("Bad Name")).toBe(false);
  });

  it("labels parameters and policies", () => {
    expect(paramsLabel(tool().input_schema)).toBe("order_id: string, verbose?: boolean|null");
    expect(paramsLabel({})).toBe("no input");
    expect(toolPolicy(tool())).toBe("asks first");
    expect(toolPolicy(tool({ read_only: true }))).toBe("runs freely");
    expect(toolPolicy(tool({ enabled: false, read_only: true }))).toBe("off");
  });

  it("summarizes servers", () => {
    const server = (over: Partial<McpServer>): McpServer => ({
      id: "s", name: "crm", transport: "http", url: "https://x", command_key: null, token_hint: null, enabled: true,
      status: "ok", error_code: null, error_message: null, protocol_version: "2026-07-28", server_info: {},
      tools_synced_at: null, tools: [tool(), tool({ id: "u", read_only: true })], ...over,
    });
    expect(describeServer(server({}))).toBe("2 tools · 2 on · 1 without approval · MCP 2026-07-28");
    expect(describeServer(server({ status: "failed", error_message: "Unreachable." }))).toBe("Not connected: Unreachable.");
  });
});

describe("connector helpers", () => {
  it("describes sync counts", () => {
    expect(describeCounts({ added: 3, updated: 0, unchanged: 12 })).toBe("3 added · 12 unchanged");
    expect(describeCounts({})).toBe("nothing to do");
  });

  it("builds configs per kind", () => {
    expect(lines(" a \n\nb\na\n")).toEqual(["a", "b"]);
    expect(buildConfig("web", { start_urls: "https://docs.example.com/\n", max_pages: "10", max_depth: "", allowed_domains: "" }))
      .toEqual({ start_urls: ["https://docs.example.com/"], max_pages: 10, max_depth: 2 });
    expect(buildConfig("github", { repository: " acme/handbook ", branch: "", path_prefix: "docs/" }))
      .toEqual({ repository: "acme/handbook", path_prefix: "docs/" });
    expect(buildConfig("folder", { root: "/srv/share", subdirectory: "" })).toEqual({ root: "/srv/share" });
  });

  it("labels the source", () => {
    const c = (kind: Connector["kind"], config: Record<string, unknown>): Connector => ({
      id: "c", knowledge_base_id: "k", name: "n", kind, config, credential_hint: null, status: "ok", last_sync_at: null,
    });
    expect(sourceLabel(c("github", { repository: "acme/handbook", branch: "main" }))).toBe("acme/handbook @ main");
    expect(sourceLabel(c("web", { start_urls: ["https://a", "https://b"] }))).toBe("https://a, https://b");
    expect(sourceLabel(c("folder", { root: "/srv", subdirectory: "hr" }))).toBe("/srv/hr");
  });
});
