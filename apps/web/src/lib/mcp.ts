/** MCP (v0.12): types mirroring the MCP API, plus pure helpers for the MCP Tools page. */

export interface McpTool {
  id: string;
  server_id: string;
  name: string;
  description: string;
  input_schema: { properties?: Record<string, { type?: string | string[] }>; required?: string[] };
  annotations: { readOnlyHint?: boolean; destructiveHint?: boolean; title?: string };
  enabled: boolean;
  read_only: boolean;
}

export interface McpServer {
  id: string;
  name: string;
  transport: "http" | "stdio";
  url: string | null;
  command_key: string | null;
  token_hint: string | null;
  enabled: boolean;
  status: "new" | "ok" | "failed";
  error_code: string | null;
  error_message: string | null;
  protocol_version: string | null;
  server_info: { name?: string; title?: string; version?: string };
  tools_synced_at: string | null;
  tools: McpTool[];
}

export interface LocalServer {
  key: string;
  description: string;
}

/** Server names prefix agent tool names (mcp_<server>_<tool>), so they are lower-case identifiers. */
export const SERVER_NAME = /^[a-z][a-z0-9_]{0,39}$/;

/** The name the agent sees for a tool (mirrors the engine's agent_name, without collision suffixes). */
export function agentToolName(server: string, tool: string): string {
  return `mcp_${server}_${tool.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "")}`.slice(0, 64);
}

/** "query: string, limit?: integer" from a tool's input schema. */
export function paramsLabel(schema: McpTool["input_schema"]): string {
  const required = new Set(schema.required ?? []);
  const entries = Object.entries(schema.properties ?? {});
  if (entries.length === 0) return "no input";
  return entries.map(([name, p]) => {
    const type = Array.isArray(p.type) ? p.type.join("|") : (p.type ?? "any");
    return `${name}${required.has(name) ? "" : "?"}: ${type}`;
  }).join(", ");
}

/** What an agent may do with the tool. */
export function toolPolicy(t: McpTool): "off" | "runs freely" | "asks first" {
  if (!t.enabled) return "off";
  return t.read_only ? "runs freely" : "asks first";
}

/** Counts for a server's summary line. */
export function describeServer(s: McpServer): string {
  if (s.status === "failed") return `Not connected: ${s.error_message ?? "unknown error"}`;
  const on = s.tools.filter((t) => t.enabled).length;
  const free = s.tools.filter((t) => t.enabled && t.read_only).length;
  return `${s.tools.length} tool${s.tools.length === 1 ? "" : "s"} · ${on} on · ${free} without approval`
    + (s.protocol_version ? ` · MCP ${s.protocol_version}` : "");
}
