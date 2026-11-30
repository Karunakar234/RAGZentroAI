/** Connectors (v0.12): types mirroring the connector API, plus pure helpers for the Connectors page. */

export type ConnectorKind = "web" | "github" | "folder";

export interface SyncRun {
  id: string;
  status: "running" | "succeeded" | "failed";
  counts: Partial<Record<"added" | "updated" | "unchanged" | "deleted" | "skipped" | "failed", number>>;
  error_code: string | null;
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface Connector {
  id: string;
  knowledge_base_id: string;
  name: string;
  kind: ConnectorKind;
  config: Record<string, unknown>;
  credential_hint: string | null;
  status: "new" | "syncing" | "ok" | "failed";
  last_sync_at: string | null;
  items?: number;
  last_sync?: SyncRun | null;
}

export interface ConnectorItem {
  external_id: string;
  document_id: string | null;
  status: "synced" | "duplicate" | "skipped" | "failed";
  detail: string | null;
  seen_at: string;
}

export const KIND_LABEL: Record<ConnectorKind, string> = {
  web: "Web pages",
  github: "GitHub repository",
  folder: "Shared folder",
};

/** "3 added · 1 updated · 12 unchanged" (zeros omitted). */
export function describeCounts(counts: SyncRun["counts"]): string {
  const order = ["added", "updated", "unchanged", "deleted", "skipped", "failed"] as const;
  const parts = order.filter((k) => (counts[k] ?? 0) > 0).map((k) => `${counts[k]} ${k}`);
  return parts.length ? parts.join(" · ") : "nothing to do";
}

/** Lines of a textarea as a clean list (blank lines and duplicates dropped). */
export function lines(text: string): string[] {
  return [...new Set(text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean))];
}

/** The connector config sent to the API for each kind's form. */
export function buildConfig(kind: ConnectorKind, form: Record<string, string>): Record<string, unknown> {
  if (kind === "web") {
    const config: Record<string, unknown> = {
      start_urls: lines(form.start_urls ?? ""),
      max_pages: Number(form.max_pages || 50),
      max_depth: Number(form.max_depth || 2),
    };
    const domains = lines(form.allowed_domains ?? "");
    if (domains.length) config.allowed_domains = domains;
    if (form.path_prefix?.trim()) config.path_prefix = form.path_prefix.trim();
    return config;
  }
  if (kind === "github") {
    const config: Record<string, unknown> = { repository: (form.repository ?? "").trim() };
    if (form.branch?.trim()) config.branch = form.branch.trim();
    if (form.path_prefix?.trim()) config.path_prefix = form.path_prefix.trim();
    return config;
  }
  const config: Record<string, unknown> = { root: form.root ?? "" };
  if (form.subdirectory?.trim()) config.subdirectory = form.subdirectory.trim();
  return config;
}

/** Where the connector reads from, in one line. */
export function sourceLabel(c: Connector): string {
  const cfg = c.config;
  if (c.kind === "web") return (cfg.start_urls as string[] | undefined)?.join(", ") ?? "";
  if (c.kind === "github") return `${String(cfg.repository ?? "")}${cfg.branch ? ` @ ${String(cfg.branch)}` : ""}${cfg.path_prefix ? ` / ${String(cfg.path_prefix)}` : ""}`;
  return `${String(cfg.root ?? "")}${cfg.subdirectory ? `/${String(cfg.subdirectory)}` : ""}`;
}
