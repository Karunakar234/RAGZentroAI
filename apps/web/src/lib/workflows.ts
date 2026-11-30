/** Visual workflows (v0.16): types, the node catalog and graph helpers. Pure, so it is unit-tested. */

export type NodeType =
  | "trigger" | "prompt" | "retrieve" | "answer" | "agent" | "multi_agent" | "sql" | "mcp_tool"
  | "condition" | "approval" | "transform" | "output";

export interface WfNode {
  id: string;
  type: NodeType;
  config: Record<string, unknown>;
  position: { x: number; y: number };
  label?: string | null;
}
export interface WfEdge { source: string; target: string; handle: string }
export interface Graph { nodes: WfNode[]; edges: WfEdge[] }
export interface Problem { node: string | null; message: string }

export interface VersionInfo { id: string; version: number; state: "draft" | "published"; note: string | null; created_by: string; created_at: string; published_at: string | null }
export interface Trigger { id: string; kind: "schedule" | "webhook"; cron: string | null; enabled: boolean; next_run_at: string | null; last_fired_at: string | null; path?: string; secret?: string; input: Record<string, unknown> }
export interface Workflow {
  id: string; name: string; description: string | null; created_at: string; updated_at: string;
  draft: (VersionInfo & { graph: Graph }) | null; problems: Problem[]; versions: VersionInfo[]; triggers: Trigger[];
}
export interface WorkflowSummary { id: string; name: string; description: string | null; updated_at: string; published_version: number | null; active_triggers: number; last_status: RunStatus | null }
export interface Template { key: string; name: string; description: string; input: Record<string, unknown>; node_types: NodeType[] }

export type RunStatus = "queued" | "running" | "awaiting_approval" | "succeeded" | "failed" | "stopped";
export interface Step { node_id: string; node_type: NodeType; status: "ok" | "error" | "skipped" | "waiting" | "denied"; output: unknown; usage: Record<string, number>; duration_ms: number; child_kind: string | null; child_id: string | null }
export interface RunApproval { id: string; node_id: string; request: { kind: string; message?: string; tool?: string; input?: unknown }; status: "pending" | "approved" | "denied"; decided_by: string | null }
export interface Run {
  id: string; workflow_id: string; status: RunStatus; trigger: string; input: Record<string, unknown>; output: { value: unknown } | null;
  error: string | null; usage: Partial<{ steps: number; model_calls: number; tokens: number; cost_usd: number; elapsed_ms: number }>;
  created_at: string; finished_at: string | null; version?: number; graph?: Graph; steps?: Step[]; approvals?: RunApproval[];
}

export interface FieldSpec { key: string; label: string; kind: "text" | "expr" | "template" | "kb" | "model" | "number" | "bool" | "map" | "list"; help?: string; required?: boolean }

export const CATALOG: Record<NodeType, { label: string; handles: string[]; color: string; fields: FieldSpec[]; help: string }> = {
  trigger: { label: "Trigger", handles: ["out"], color: "accent", help: "Where a run starts; its input is `input`.", fields: [{ key: "fields", label: "Input fields (comma-separated)", kind: "list" }] },
  prompt: { label: "Prompt template", handles: ["out"], color: "accent", help: "Builds text from a template ({{ }}) or a Prompt Library prompt.", fields: [
    { key: "template", label: "Template", kind: "template" }, { key: "prompt_id", label: "…or Prompt Library id", kind: "text" },
    { key: "variables", label: "Variables (name = {{ value }}, one per line)", kind: "map" }] },
  retrieve: { label: "Retrieve", handles: ["out"], color: "ok", help: "Searches a knowledge base; outputs passages and text.", fields: [
    { key: "knowledge_base_id", label: "Knowledge base", kind: "kb", required: true }, { key: "query", label: "Query", kind: "template", required: true },
    { key: "k", label: "Results", kind: "number" }] },
  answer: { label: "Answer (RAG)", handles: ["out"], color: "ok", help: "A cited answer from a knowledge base.", fields: [
    { key: "knowledge_base_id", label: "Knowledge base", kind: "kb", required: true }, { key: "question", label: "Question", kind: "template", required: true },
    { key: "model", label: "Model", kind: "model", required: true }] },
  agent: { label: "Agent", handles: ["out"], color: "warn", help: "A research agent; tools with side effects pause the run for approval.", fields: [
    { key: "knowledge_base_id", label: "Knowledge base", kind: "kb", required: true }, { key: "task", label: "Task", kind: "template", required: true },
    { key: "model", label: "Model", kind: "model", required: true }, { key: "mcp", label: "Offer MCP tools", kind: "bool" }] },
  multi_agent: { label: "Multi-agent team", handles: ["out"], color: "warn", help: "A supervisor and specialists (v0.14).", fields: [
    { key: "knowledge_base_id", label: "Knowledge base", kind: "kb", required: true }, { key: "task", label: "Task", kind: "template", required: true },
    { key: "model", label: "Model", kind: "model", required: true }] },
  sql: { label: "SQL question", handles: ["out"], color: "ok", help: "Answers a question with SQL over the knowledge base's tables.", fields: [
    { key: "knowledge_base_id", label: "Knowledge base", kind: "kb", required: true }, { key: "question", label: "Question", kind: "template", required: true },
    { key: "model", label: "Model", kind: "model", required: true }] },
  mcp_tool: { label: "MCP tool", handles: ["out"], color: "bad", help: "Calls a connected tool; unless marked read-only it waits for approval.", fields: [
    { key: "tool", label: "Tool (mcp_…)", kind: "text", required: true }, { key: "arguments", label: "Arguments (name = {{ value }}, one per line)", kind: "map" }] },
  condition: { label: "Condition", handles: ["true", "false"], color: "neutral", help: "Branches on an expression.", fields: [{ key: "expression", label: "Expression", kind: "expr", required: true }] },
  approval: { label: "Approval", handles: ["approved", "denied"], color: "bad", help: "Waits for a person to approve or deny.", fields: [{ key: "message", label: "Message", kind: "template", required: true }] },
  transform: { label: "Transform", handles: ["out"], color: "neutral", help: "Computes a value with a safe expression.", fields: [{ key: "expression", label: "Expression", kind: "expr", required: true }] },
  output: { label: "Output", handles: [], color: "accent", help: "The run's result.", fields: [{ key: "value", label: "Value (expression)", kind: "expr", required: true }] },
};

export const NODE_TYPES = Object.keys(CATALOG) as NodeType[];

/** A fresh, unique node id like `answer2`. */
export function newNodeId(graph: Graph, type: NodeType): string {
  const base = type.replace(/_/g, "");
  const taken = new Set(graph.nodes.map((n) => n.id));
  for (let i = 1; ; i++) {
    const id = `${base}${i}`;
    if (!taken.has(id)) return id;
  }
}

export function addNode(graph: Graph, type: NodeType, position?: { x: number; y: number }): Graph {
  const id = newNodeId(graph, type);
  const y = Math.max(0, ...graph.nodes.map((n) => n.position.y)) + 120;
  return { ...graph, nodes: [...graph.nodes, { id, type, config: {}, position: position ?? { x: 0, y: graph.nodes.length ? y : 0 } }] };
}

export function removeNode(graph: Graph, id: string): Graph {
  return { nodes: graph.nodes.filter((n) => n.id !== id), edges: graph.edges.filter((e) => e.source !== id && e.target !== id) };
}

/** Add a connection; the same connection twice, a self-loop or a handle the source does not have are refused. */
export function connect(graph: Graph, source: string, handle: string, target: string): Graph | string {
  const from = graph.nodes.find((n) => n.id === source);
  const to = graph.nodes.find((n) => n.id === target);
  if (!from || !to) return "Choose both nodes.";
  if (source === target) return "A node cannot connect to itself.";
  if (!CATALOG[from.type].handles.includes(handle)) return `A ${CATALOG[from.type].label} node has no “${handle}” output.`;
  if (to.type === "trigger") return "The trigger cannot have incoming connections.";
  if (graph.edges.some((e) => e.source === source && e.target === target && e.handle === handle)) return "That connection already exists.";
  if (reaches(graph, target, source)) return "That connection would create a cycle.";
  return { ...graph, edges: [...graph.edges, { source, target, handle }] };
}

export function disconnect(graph: Graph, edge: WfEdge): Graph {
  return { ...graph, edges: graph.edges.filter((e) => !(e.source === edge.source && e.target === edge.target && e.handle === edge.handle)) };
}

/** Is `to` reachable from `from` along connections? */
export function reaches(graph: Graph, from: string, to: string): boolean {
  const seen = new Set<string>();
  const stack = [from];
  while (stack.length) {
    const x = stack.pop()!;
    if (x === to) return true;
    if (seen.has(x)) continue;
    seen.add(x);
    for (const e of graph.edges) if (e.source === x) stack.push(e.target);
  }
  return false;
}

export function setConfig(graph: Graph, id: string, key: string, value: unknown): Graph {
  return {
    ...graph,
    nodes: graph.nodes.map((n) => {
      if (n.id !== id) return n;
      const config = { ...n.config };
      if (value === "" || value === undefined || value === null) delete config[key];
      else config[key] = value;
      return { ...n, config };
    }),
  };
}

export function moveNode(graph: Graph, id: string, position: { x: number; y: number }): Graph {
  return { ...graph, nodes: graph.nodes.map((n) => (n.id === id ? { ...n, position: { x: Math.round(position.x), y: Math.round(position.y) } } : n)) };
}

/** "name = value" lines <-> a map (prompt variables, tool arguments). */
export function parseMap(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split("\n")) {
    const at = line.indexOf("=");
    if (at <= 0) continue;
    const key = line.slice(0, at).trim();
    if (key) out[key] = line.slice(at + 1).trim();
  }
  return out;
}

export function formatMap(map: unknown): string {
  return map && typeof map === "object" ? Object.entries(map as Record<string, unknown>).map(([k, v]) => `${k} = ${String(v)}`).join("\n") : "";
}

export function problemsByNode(problems: Problem[]): Map<string | null, string[]> {
  const out = new Map<string | null, string[]>();
  for (const p of problems) out.set(p.node, [...(out.get(p.node) ?? []), p.message]);
  return out;
}

export const RUN_STATUS_TEXT: Record<RunStatus, string> = {
  queued: "Queued",
  running: "Running",
  awaiting_approval: "Waiting for approval",
  succeeded: "Succeeded",
  failed: "Failed",
  stopped: "Stopped",
};

export const STEP_TONE: Record<Step["status"], "ok" | "bad" | "neutral" | "warn"> = {
  ok: "ok", error: "bad", skipped: "neutral", waiting: "warn", denied: "bad",
};

export const isActive = (s: RunStatus | null | undefined) => s === "queued" || s === "running" || s === "awaiting_approval";

/** Short preview of a node output for the run view. */
export function preview(value: unknown, max = 240): string {
  if (value === null || value === undefined) return "";
  const text = typeof value === "string" ? value : JSON.stringify(value);
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

/** Common cron presets offered in the schedule form (UTC). */
export const CRON_PRESETS = [
  { cron: "0 9 * * 1-5", label: "Weekdays at 09:00 UTC" },
  { cron: "0 * * * *", label: "Every hour" },
  { cron: "*/15 * * * *", label: "Every 15 minutes" },
  { cron: "0 6 * * 1", label: "Mondays at 06:00 UTC" },
];
