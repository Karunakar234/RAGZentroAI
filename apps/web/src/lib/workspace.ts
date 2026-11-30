/** v0.15 workspace helpers (prompt library, API keys, developer portal, RAG studio). Pure, so they are unit-tested. */

import type { SearchHit } from "@/lib/knowledge";

// ---------------------------------------------------------------- prompt library
export interface PromptSummary {
  id: string;
  name: string;
  description: string | null;
  version: number | null;
  template: string | null;
  variables: string[];
  created_at: string;
  updated_at: string;
}
export interface PromptVersion { version: number; template: string; variables: string[]; note: string | null; created_by: string; created_at: string }
export interface PromptDetail extends PromptSummary { versions: PromptVersion[] }

const VARIABLE = /\{\{\s*([A-Za-z_][A-Za-z0-9_]{0,39})\s*\}\}/g;

/** The same rule as the server (`prompts/render.py`): distinct {{names}} in order of first use. */
export function templateVariables(template: string): string[] {
  return [...new Set([...template.matchAll(VARIABLE)].map((m) => m[1]))];
}

/** A client-side preview; the server renders again (and is the authority). */
export function renderPreview(template: string, values: Record<string, string>): string {
  return template.replace(VARIABLE, (whole, name: string) => (values[name]?.trim() ? values[name] : whole));
}

export function templateProblem(template: string): string | null {
  if (!template.trim()) return "The template is empty.";
  if (template.length > 8000) return "A template has at most 8,000 characters.";
  const rest = template.replace(VARIABLE, "");
  if (rest.includes("{{") || rest.includes("}}")) return "Unbalanced or invalid {{variable}}: use letters, digits and _.";
  if (templateVariables(template).length > 20) return "A template has at most 20 variables.";
  return null;
}

// ---------------------------------------------------------------- API keys
export interface ApiKeyRow {
  id: string;
  name: string;
  hint: string;
  status: "active" | "revoked" | "expired";
  created_by: string;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
}
export interface CreatedKey extends ApiKeyRow { key: string }

export function relativeTime(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "never";
  const s = Math.round((new Date(iso).getTime() - now.getTime()) / 1000);
  const abs = Math.abs(s);
  const [n, unit] = abs < 60 ? [abs, "second"] : abs < 3600 ? [Math.round(abs / 60), "minute"]
    : abs < 86_400 ? [Math.round(abs / 3600), "hour"] : [Math.round(abs / 86_400), "day"];
  const text = `${n} ${unit}${n === 1 ? "" : "s"}`;
  return s < 0 ? `${text} ago` : `in ${text}`;
}

// ---------------------------------------------------------------- developer portal (OpenAPI)
export interface OpenApiDoc {
  info?: { title?: string; version?: string };
  paths?: Record<string, Record<string, { tags?: string[]; summary?: string; operationId?: string; parameters?: { name: string; in: string; required?: boolean }[]; requestBody?: unknown }>>;
}
export interface Operation { method: string; path: string; tag: string; summary: string; params: string[]; body: boolean }

const METHODS = ["get", "post", "put", "patch", "delete"];

export function operations(doc: OpenApiDoc): Operation[] {
  const ops: Operation[] = [];
  for (const [path, item] of Object.entries(doc.paths ?? {})) {
    for (const method of METHODS) {
      const op = item[method];
      if (!op) continue;
      ops.push({
        method: method.toUpperCase(), path, tag: op.tags?.[0] ?? "Other", summary: op.summary ?? "",
        params: (op.parameters ?? []).filter((p) => p.in === "query").map((p) => p.name),
        body: Boolean(op.requestBody) || ["POST", "PUT", "PATCH"].includes(method.toUpperCase()),
      });
    }
  }
  return ops.sort((a, b) => a.tag.localeCompare(b.tag) || a.path.localeCompare(b.path) || METHODS.indexOf(a.method.toLowerCase()) - METHODS.indexOf(b.method.toLowerCase()));
}

export function groupByTag(ops: Operation[]): [string, Operation[]][] {
  const groups = new Map<string, Operation[]>();
  for (const op of ops) groups.set(op.tag, [...(groups.get(op.tag) ?? []), op]);
  return [...groups.entries()];
}

/** A copyable curl command. The key stays a shell variable, never a real value. */
export function curlExample(op: Operation, base = "$RAGZ_API_URL"): string {
  const lines = [`curl -X ${op.method} "${base}${op.path}"`, `  -H "Authorization: Bearer $RAGZ_API_KEY"`];
  if (op.body) lines.push(`  -H "Content-Type: application/json"`, `  -d '{}'`);
  return lines.join(" \\\n");
}

// ---------------------------------------------------------------- RAG strategy studio
/** Share of the top results two strategies have in common (by chunk), 0..1. */
export function overlap(a: SearchHit[], b: SearchHit[]): number {
  if (a.length === 0 && b.length === 0) return 1;
  const ids = new Set(a.map((h) => h.id));
  const common = b.filter((h) => ids.has(h.id)).length;
  return common / Math.max(a.length, b.length);
}
