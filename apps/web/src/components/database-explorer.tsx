"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, Eye, EyeOff, Play, RefreshCw, Trash2, Upload } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type FormEvent, useRef, useState } from "react";

import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { SqlBlock } from "@/components/sql-block";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import {
  type Cell, DATA_FILE_TYPES, type DataSource, type DataTable, type DiscoveredTable, formatCell, MAX_DATA_MB, maskConnection,
  picksFrom, type QueryResult, summarize, toggleColumn, visibility,
} from "@/lib/data";
import { getJson, send } from "@/lib/knowledge";
import { readProblem } from "@/lib/models";
import { cn } from "@/lib/utils";

export function DatabaseExplorer() {
  const params = useSearchParams();
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const [kbId, setKbId] = useState(params.get("kb") ?? "");
  const activeKb = kbId || kbs.data?.[0]?.id || "";
  const sources = useQuery({
    queryKey: ["data-sources", activeKb],
    queryFn: () => getJson<{ data: DataSource[] }>(`/api/knowledge-bases/${activeKb}/data-sources`).then((r) => r.data),
    enabled: Boolean(activeKb),
  });
  const noKbs = kbs.isSuccess && kbs.data.length === 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-3">
        <label className="block text-xs font-medium text-muted">
          Knowledge base
          <select className={cn(fieldClass, "mt-1 min-w-56")} value={activeKb} onChange={(e) => setKbId(e.target.value)}>
            {(kbs.data ?? []).map((k) => <option key={k.id} value={k.id}>{k.name}</option>)}
          </select>
        </label>
        {sources.data && <p className="text-sm text-muted" role="status">{summarize(sources.data)}</p>}
      </div>
      {kbs.isError && <p role="alert" className="text-sm text-bad">{kbs.error.message}</p>}
      {sources.isError && <p role="alert" className="text-sm text-bad">{sources.error.message}</p>}
      {noKbs && (
        <Card>
          <CardTitle>No knowledge base yet</CardTitle>
          <CardDescription>Create one first. <Link className="text-accent underline" href="/knowledge">Go to Knowledge Bases</Link></CardDescription>
        </Card>
      )}
      {activeKb && (
        <>
          <div className="grid gap-6 lg:grid-cols-2">
            <UploadCard kbId={activeKb} />
            <PostgresCard kbId={activeKb} />
          </div>
          {(sources.data ?? []).map((s) => <SourceCard key={s.id} source={s} kbId={activeKb} />)}
          <QueryCard kbId={activeKb} />
        </>
      )}
    </div>
  );
}

function useRefresh(kbId: string) {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["data-sources", kbId] });
}

function UploadCard({ kbId }: { kbId: string }) {
  const refresh = useRefresh(kbId);
  const input = useRef<HTMLInputElement>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const upload = useMutation({
    mutationFn: async (file: File) => {
      if (file.size > MAX_DATA_MB * 1_048_576) throw new Error(`Data files may be at most ${MAX_DATA_MB} MB.`);
      const res = await fetch(`/api/knowledge-bases/${kbId}/data-sources/upload?filename=${encodeURIComponent(file.name)}`, {
        method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
      });
      if (!res.ok) throw new Error(await readProblem(res));
      return (await res.json()) as DataSource;
    },
    onSuccess: async (s) => {
      setMessage({ ok: true, text: `Added ${s.name}: ${s.tables.map((t) => `${t.sql_name} (${t.row_count} rows)`).join(", ")}.` });
      await refresh();
    },
    onError: (e: Error) => setMessage({ ok: false, text: e.message }),
    onSettled: () => { if (input.current) input.current.value = ""; },
  });
  return (
    <Card className="space-y-3">
      <CardTitle>Upload a spreadsheet</CardTitle>
      <CardDescription>
        CSV, TSV or XLSX up to {MAX_DATA_MB} MB. Each sheet becomes a table; column types are inferred and formulas are
        never run (their saved values are used).
      </CardDescription>
      <label className="block text-xs font-medium text-muted">
        Data file
        <input ref={input} type="file" accept={DATA_FILE_TYPES} className={cn(fieldClass, "mt-1")} disabled={upload.isPending}
          onChange={(e) => { const f = e.target.files?.[0]; if (f) { setMessage(null); upload.mutate(f); } }} />
      </label>
      {upload.isPending && <p className="text-xs text-muted" role="status"><Upload aria-hidden="true" className="mr-1 inline h-3 w-3" />Uploading…</p>}
      {message && <p role={message.ok ? "status" : "alert"} className={cn("text-xs", message.ok ? "text-muted" : "text-bad")}>{message.text}</p>}
    </Card>
  );
}

function PostgresCard({ kbId }: { kbId: string }) {
  const refresh = useRefresh(kbId);
  const [connection, setConnection] = useState("");
  const [name, setName] = useState("");
  const [found, setFound] = useState<{ hint: string; tables: DiscoveredTable[] } | null>(null);
  const [checked, setChecked] = useState<Record<string, Set<string>>>({});
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const discover = useMutation({
    mutationFn: async () => (await (await send(`/api/knowledge-bases/${kbId}/data-sources/postgres/discover`, "POST", { connection }))
      .json()) as { connection_hint: string; tables: DiscoveredTable[] },
    onSuccess: (r) => {
      setFound({ hint: r.connection_hint, tables: r.tables });
      setChecked({});
      setMessage(r.tables.length ? null : { ok: false, text: "This role cannot read any table." });
    },
    onError: (e: Error) => { setFound(null); setMessage({ ok: false, text: e.message }); },
  });
  const importTables = useMutation({
    mutationFn: async () => (await (await send(`/api/knowledge-bases/${kbId}/data-sources/postgres`, "POST", {
      name: name.trim(), connection, tables: picksFrom(found?.tables ?? [], checked),
    })).json()) as DataSource,
    onSuccess: async (s) => {
      setMessage({ ok: true, text: `Imported ${s.tables.length} table${s.tables.length === 1 ? "" : "s"} from ${s.connection_hint}.` });
      setConnection(""); setFound(null); setChecked({}); setName("");
      await refresh();
    },
    onError: (e: Error) => setMessage({ ok: false, text: e.message }),
  });

  const toggle = (key: string, column: string | null, columns: string[]) => {
    setChecked((prev) => {
      const next = { ...prev };
      const set = new Set(prev[key] ?? []);
      if (column === null) {
        next[key] = set.size === columns.length ? new Set() : new Set(columns);
      } else {
        if (set.has(column)) set.delete(column); else set.add(column);
        next[key] = set;
      }
      return next;
    });
  };
  const picks = picksFrom(found?.tables ?? [], checked);

  const onDiscover = (e: FormEvent) => { e.preventDefault(); setMessage(null); discover.mutate(); };
  return (
    <Card className="space-y-3">
      <CardTitle>Connect PostgreSQL (read-only snapshot)</CardTitle>
      <CardDescription>
        Use a role that can only SELECT. The chosen tables and columns are copied here (up to 50,000 rows each);
        questions never run against your database. The connection string is stored encrypted and never shown again.
      </CardDescription>
      <form onSubmit={onDiscover} className="space-y-2">
        <label className="block text-xs font-medium text-muted">
          Connection string
          <input type="password" autoComplete="off" className={cn(fieldClass, "mt-1 font-mono")} value={connection}
            placeholder="postgresql://readonly:password@db.example.com:5432/sales" maxLength={2000}
            onChange={(e) => { setConnection(e.target.value); setFound(null); }} />
        </label>
        {connection && <p className="break-all font-mono text-[11px] text-muted">{maskConnection(connection)}</p>}
        <Button type="submit" variant="outline" disabled={connection.length < 10 || discover.isPending}>
          <Database aria-hidden="true" className="h-4 w-4" />{discover.isPending ? "Connecting…" : "Show tables"}
        </Button>
      </form>
      {found && found.tables.length > 0 && (
        <div className="space-y-2">
          <p className="text-xs text-muted">Readable by {found.hint}. Pick the tables and columns to copy:</p>
          <ul className="max-h-72 space-y-2 overflow-auto text-xs" aria-label="Tables in the database">
            {found.tables.map((t) => {
              const key = `${t.schema}.${t.table}`;
              const cols = t.columns.map((c) => c.name);
              return (
                <li key={key}>
                  <label className="flex items-center gap-2 font-medium">
                    <input type="checkbox" checked={(checked[key]?.size ?? 0) === cols.length} onChange={() => toggle(key, null, cols)} />
                    {key}
                  </label>
                  <div className="ml-6 flex flex-wrap gap-x-3">
                    {t.columns.map((c) => (
                      <label key={c.name} className="flex items-center gap-1 text-muted">
                        <input type="checkbox" checked={checked[key]?.has(c.name) ?? false} onChange={() => toggle(key, c.name, cols)} />
                        {c.name} <span className="text-[10px]">{c.type}</span>
                      </label>
                    ))}
                  </div>
                </li>
              );
            })}
          </ul>
          <label className="block text-xs font-medium text-muted">
            Source name
            <input className={cn(fieldClass, "mt-1")} value={name} maxLength={200} onChange={(e) => setName(e.target.value)} placeholder="Sales database" />
          </label>
          <Button type="button" disabled={!name.trim() || picks.length === 0 || importTables.isPending} onClick={() => importTables.mutate()}>
            {importTables.isPending ? "Importing…" : `Import ${picks.length} table${picks.length === 1 ? "" : "s"}`}
          </Button>
        </div>
      )}
      {message && <p role={message.ok ? "status" : "alert"} className={cn("text-xs", message.ok ? "text-muted" : "text-bad")}>{message.text}</p>}
    </Card>
  );
}

function SourceCard({ source, kbId }: { source: DataSource; kbId: string }) {
  const refresh = useRefresh(kbId);
  const [error, setError] = useState<string | null>(null);
  const sync = useMutation({
    mutationFn: () => send(`/api/data-sources/${source.id}/sync`, "POST"),
    onSuccess: async () => { setError(null); await refresh(); },
    onError: (e: Error) => setError(e.message),
  });
  const remove = useMutation({
    mutationFn: () => send(`/api/data-sources/${source.id}`, "DELETE"),
    onSuccess: refresh,
    onError: (e: Error) => setError(e.message),
  });
  return (
    <Card className="space-y-3" aria-label={`Data source ${source.name}`}>
      <div className="flex flex-wrap items-center gap-2">
        <CardTitle className="mr-auto">{source.name}</CardTitle>
        <Badge tone="neutral">{source.kind === "postgres" ? "PostgreSQL snapshot" : "Upload"}</Badge>
        {source.status === "failed" && <Badge tone="bad">sync failed</Badge>}
        {source.kind === "postgres" && (
          <Button size="sm" variant="outline" disabled={sync.isPending} onClick={() => sync.mutate()}>
            <RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />{sync.isPending ? "Syncing…" : "Sync"}
          </Button>
        )}
        <Button size="sm" variant="ghost" aria-label={`Delete ${source.name}`} disabled={remove.isPending}
          onClick={() => { if (window.confirm(`Delete ${source.name} and its tables?`)) remove.mutate(); }}>
          <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
        </Button>
      </div>
      {source.connection_hint && (
        <p className="font-mono text-[11px] text-muted">{source.connection_hint}{source.synced_at ? ` · synced ${new Date(source.synced_at).toLocaleString()}` : ""}</p>
      )}
      {source.error_message && <p role="alert" className="text-xs text-bad">{source.error_message}</p>}
      {error && <p role="alert" className="text-xs text-bad">{error}</p>}
      <ul className="space-y-3">
        {source.tables.map((t) => <TableRow key={t.id} table={t} kbId={kbId} />)}
      </ul>
    </Card>
  );
}

function TableRow({ table, kbId }: { table: DataTable; kbId: string }) {
  const refresh = useRefresh(kbId);
  const [preview, setPreview] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const update = useMutation({
    mutationFn: (body: { enabled?: boolean; columns?: Record<string, boolean> }) => send(`/api/data-tables/${table.id}`, "PATCH", body),
    onSuccess: async () => { setError(null); await refresh(); },
    onError: (e: Error) => setError(e.message),
  });
  const rows = useQuery({
    queryKey: ["data-rows", table.id],
    queryFn: () => getJson<{ rows: Cell[][] }>(`/api/data-tables/${table.id}/rows?limit=20`).then((r) => r.rows),
    enabled: preview,
  });
  return (
    <li className="rounded-xl border border-glass-border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <code className="font-mono font-medium">{table.sql_name}</code>
        {table.original_name !== table.sql_name && <span className="text-xs text-muted">from “{table.original_name}”</span>}
        <span className="text-xs text-muted">{table.row_count.toLocaleString("en-US")} rows · {visibility(table)}</span>
        <label className="ml-auto flex items-center gap-1 text-xs">
          <input type="checkbox" checked={table.enabled} disabled={update.isPending}
            onChange={() => update.mutate({ enabled: !table.enabled })} />
          Queryable
        </label>
        <Button size="sm" variant="ghost" onClick={() => setPreview((p) => !p)} aria-expanded={preview}>
          {preview ? "Hide rows" : "Preview"}
        </Button>
      </div>
      <div className="mt-2 flex flex-wrap gap-1" role="group" aria-label={`Columns of ${table.sql_name}`}>
        {table.columns.map((c) => (
          <button key={c.name} type="button" disabled={update.isPending} aria-pressed={c.allowed}
            title={c.allowed ? "Visible to queries: click to hide" : "Hidden from queries: click to allow"}
            onClick={() => update.mutate(toggleColumn(table, c.name))}
            className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[11px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
              c.allowed ? "border-glass-border text-fg" : "border-dashed border-glass-border text-muted line-through")}>
            {c.allowed ? <Eye aria-hidden="true" className="h-3 w-3" /> : <EyeOff aria-hidden="true" className="h-3 w-3" />}
            {c.name}<span className="text-[10px] text-muted">{c.type}</span>
          </button>
        ))}
      </div>
      {error && <p role="alert" className="mt-1 text-xs text-bad">{error}</p>}
      {preview && rows.data && <ResultTable columns={table.columns.map((c) => c.name)} rows={rows.data} hidden={new Set(table.columns.filter((c) => !c.allowed).map((c) => c.name))} />}
      {preview && rows.isError && <p role="alert" className="text-xs text-bad">{rows.error.message}</p>}
    </li>
  );
}

function ResultTable({ columns, rows, hidden }: { columns: string[]; rows: Cell[][]; hidden?: Set<string> }) {
  return (
    <div className="mt-2 max-h-80 overflow-auto">
      <table className="w-full text-left text-xs">
        <thead><tr>{columns.map((c) => (
          <th key={c} scope="col" className={cn("border-b border-glass-border px-1 py-0.5 font-semibold", hidden?.has(c) && "text-muted line-through")}>{c}</th>
        ))}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className="px-1 py-0.5">{formatCell(v)}</td>)}</tr>)}</tbody>
      </table>
      {rows.length === 0 && <p className="text-xs text-muted">(no rows)</p>}
    </div>
  );
}

function QueryCard({ kbId }: { kbId: string }) {
  const [sql, setSql] = useState("");
  const run = useMutation({
    mutationFn: async () => (await (await send(`/api/knowledge-bases/${kbId}/data-query`, "POST", { sql })).json()) as QueryResult,
  });
  const onSubmit = (e: FormEvent) => { e.preventDefault(); run.mutate(); };
  return (
    <Card className="space-y-3">
      <CardTitle>Query</CardTitle>
      <CardDescription>
        One read-only SQLite SELECT over the queryable tables and visible columns: the same sandbox chat and agents use.
        Ask questions in plain words in AI Chat.
      </CardDescription>
      <form onSubmit={onSubmit} className="space-y-2">
        <label className="block text-xs font-medium text-muted">
          SQL
          <textarea className={cn(fieldClass, "mt-1 min-h-24 font-mono")} value={sql} maxLength={5000}
            placeholder="SELECT region, sum(amount) AS total FROM sales GROUP BY region" onChange={(e) => setSql(e.target.value)} />
        </label>
        <Button type="submit" disabled={sql.trim().length < 6 || run.isPending}>
          <Play aria-hidden="true" className="h-4 w-4" />{run.isPending ? "Running…" : "Run"}
        </Button>
      </form>
      {run.isError && <p role="alert" className="text-xs text-bad">{run.error.message}</p>}
      {run.data && (
        <div aria-label="Query result">
          <p className="text-xs text-muted" role="status">
            {run.data.row_count} row{run.data.row_count === 1 ? "" : "s"}{run.data.truncated ? " (more not shown)" : ""} in {run.data.elapsed_ms} ms
            {run.data.tables.length ? ` · from ${run.data.tables.join(", ")}` : ""}
          </p>
          <SqlBlock sql={run.data.sql} label="SQL that ran" />
          <ResultTable columns={run.data.columns} rows={run.data.rows} />
        </div>
      )}
    </Card>
  );
}
