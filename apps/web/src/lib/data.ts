/** Structured data (v0.11): types mirroring the data API, plus pure helpers for the Database Explorer. */

export type ColumnType = "integer" | "real" | "text";
export type Cell = string | number | boolean | null;

export interface DataColumn {
  name: string;
  original: string;
  type: ColumnType;
  allowed: boolean;
}

export interface DataTable {
  id: string;
  source_id: string;
  sql_name: string;
  original_name: string;
  columns: DataColumn[];
  enabled: boolean;
  row_count: number;
}

export interface DataSource {
  id: string;
  knowledge_base_id: string;
  name: string;
  kind: "upload" | "postgres";
  connection_hint: string | null;
  status: "ready" | "failed";
  error_code: string | null;
  error_message: string | null;
  synced_at: string | null;
  tables: DataTable[];
}

export interface DiscoveredTable {
  schema: string;
  table: string;
  columns: { name: string; type: string }[];
}

export interface QueryResult {
  sql: string;
  columns: string[];
  rows: Cell[][];
  row_count: number;
  truncated: boolean;
  elapsed_ms: number;
  tables: string[];
}

export const DATA_FILE_TYPES = ".csv,.tsv,.xlsx";
export const MAX_DATA_MB = 20;

/** "orders: 3 of 5 columns" — what a query can actually see of a table. */
export function visibility(t: DataTable): string {
  if (!t.enabled) return "hidden from queries";
  const allowed = t.columns.filter((c) => c.allowed).length;
  return allowed === t.columns.length ? `all ${allowed} columns visible` : `${allowed} of ${t.columns.length} columns visible`;
}

/** Totals across a knowledge base's sources. */
export function summarize(sources: DataSource[]): string {
  const tables = sources.flatMap((s) => s.tables);
  const enabled = tables.filter((t) => t.enabled);
  const rows = enabled.reduce((n, t) => n + t.row_count, 0);
  if (tables.length === 0) return "No tables yet.";
  return `${sources.length} source${sources.length === 1 ? "" : "s"}, ${enabled.length} of ${tables.length} table${tables.length === 1 ? "" : "s"} queryable, ${rows.toLocaleString("en-US")} rows`;
}

/** A cell for display: NULL is explicit, long text is cut. */
export function formatCell(v: Cell, max = 120): string {
  if (v === null) return "NULL";
  const s = String(v);
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

/**
 * The connection string with its password masked, for showing what the user typed back to them. The server
 * never returns a connection string; this is only for the form.
 */
export function maskConnection(dsn: string): string {
  return dsn
    .replace(/(postgres(?:ql)?:\/\/[^:/@\s]+):[^@\s]*@/i, "$1:•••@")
    .replace(/(password\s*=\s*)('[^']*'|\S+)/i, "$1•••");
}

/** Import picks from the discovery tree: only checked tables, with their checked columns. */
export function picksFrom(
  discovered: DiscoveredTable[],
  checked: Record<string, Set<string>>,
): { schema: string; table: string; columns: string[] }[] {
  return discovered
    .map((t) => ({ t, cols: checked[`${t.schema}.${t.table}`] }))
    .filter(({ cols }) => cols && cols.size > 0)
    .map(({ t, cols }) => ({ schema: t.schema, table: t.table, columns: t.columns.map((c) => c.name).filter((c) => cols.has(c)) }));
}

/** The allow-list change for toggling one column (the API takes a partial map). */
export function toggleColumn(t: DataTable, column: string): { columns: Record<string, boolean> } {
  const col = t.columns.find((c) => c.name === column);
  return { columns: { [column]: !(col?.allowed ?? true) } };
}
