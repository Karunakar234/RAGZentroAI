"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type FormEvent, useState } from "react";

import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import {
  buildConfig, type Connector, type ConnectorItem, type ConnectorKind, describeCounts, KIND_LABEL, sourceLabel,
} from "@/lib/connectors";
import { getJson, send } from "@/lib/knowledge";
import { cn } from "@/lib/utils";

export function Connectors() {
  const params = useSearchParams();
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const [kbId, setKbId] = useState(params.get("kb") ?? "");
  const activeKb = kbId || kbs.data?.[0]?.id || "";
  const list = useQuery({
    queryKey: ["connectors", activeKb],
    queryFn: () => getJson<{ data: Connector[] }>(`/api/knowledge-bases/${activeKb}/connectors`).then((r) => r.data),
    enabled: Boolean(activeKb),
    // keep polling while a sync runs
    refetchInterval: (q) => (q.state.data?.some((c) => c.status === "syncing") ? 2000 : false),
  });
  const noKbs = kbs.isSuccess && kbs.data.length === 0;
  return (
    <div className="space-y-6">
      <label className="block text-xs font-medium text-muted">
        Knowledge base
        <select className={cn(fieldClass, "mt-1 min-w-56")} value={activeKb} onChange={(e) => setKbId(e.target.value)}>
          {(kbs.data ?? []).map((k) => <option key={k.id} value={k.id}>{k.name}</option>)}
        </select>
      </label>
      {kbs.isError && <p role="alert" className="text-sm text-bad">{kbs.error.message}</p>}
      {list.isError && <p role="alert" className="text-sm text-bad">{list.error.message}</p>}
      {noKbs && (
        <Card>
          <CardTitle>No knowledge base yet</CardTitle>
          <CardDescription>Create one first. <Link className="text-accent underline" href="/knowledge">Go to Knowledge Bases</Link></CardDescription>
        </Card>
      )}
      {activeKb && <AddConnector kbId={activeKb} />}
      {list.data?.length === 0 && <p className="text-sm text-muted" role="status">No connectors yet.</p>}
      {(list.data ?? []).map((c) => <ConnectorCard key={c.id} connector={c} kbId={activeKb} />)}
    </div>
  );
}

function AddConnector({ kbId }: { kbId: string }) {
  const qc = useQueryClient();
  const options = useQuery({ queryKey: ["connector-options"], queryFn: () => getJson<{ folder_roots: string[] }>("/api/connector-options") });
  const [kind, setKind] = useState<ConnectorKind>("web");
  const [name, setName] = useState("");
  const [form, setForm] = useState<Record<string, string>>({});
  const [credential, setCredential] = useState("");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const roots = options.data?.folder_roots ?? [];
  const field = (key: string) => ({ value: form[key] ?? "", onChange: (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value }) });
  const create = useMutation({
    mutationFn: async () => {
      const config = buildConfig(kind, kind === "folder" ? { root: roots[0] ?? "", ...form } : form);
      const created = (await (await send(`/api/knowledge-bases/${kbId}/connectors`, "POST", {
        name: name.trim(), kind, config, ...(kind === "github" && credential ? { credential } : {}),
      })).json()) as Connector;
      await send(`/api/connectors/${created.id}/sync`, "POST");
      return created;
    },
    onSuccess: async (c) => {
      setMessage({ ok: true, text: `Added ${c.name}; the first sync has started.` });
      setName(""); setForm({}); setCredential("");
      await qc.invalidateQueries({ queryKey: ["connectors", kbId] });
    },
    onError: (e: Error) => setMessage({ ok: false, text: e.message }),
  });
  const onSubmit = (e: FormEvent) => { e.preventDefault(); setMessage(null); create.mutate(); };
  return (
    <Card className="space-y-3">
      <CardTitle>Add a connector</CardTitle>
      <CardDescription>
        Synced pages and files become documents of this knowledge base: changed ones get a new version, removed ones are
        deleted, and citations link to the original. Their text is treated as untrusted, like any upload.
      </CardDescription>
      <form onSubmit={onSubmit} className="grid gap-3 sm:grid-cols-2">
        <label className="block text-xs font-medium text-muted">
          Kind
          <select className={cn(fieldClass, "mt-1")} value={kind} onChange={(e) => { setKind(e.target.value as ConnectorKind); setForm({}); }}>
            <option value="web">{KIND_LABEL.web}</option>
            <option value="github">{KIND_LABEL.github}</option>
            <option value="folder" disabled={roots.length === 0}>{KIND_LABEL.folder}{roots.length === 0 ? " (none shared)" : ""}</option>
          </select>
        </label>
        <label className="block text-xs font-medium text-muted">
          Name
          <input className={cn(fieldClass, "mt-1")} value={name} maxLength={200} placeholder="Help center" onChange={(e) => setName(e.target.value)} />
        </label>
        {kind === "web" && (
          <>
            <label className="block text-xs font-medium text-muted sm:col-span-2">
              Start URLs (one per line)
              <textarea className={cn(fieldClass, "mt-1 min-h-16 font-mono")} placeholder="https://docs.example.com/" {...field("start_urls")} />
            </label>
            <label className="block text-xs font-medium text-muted">
              Allowed domains (one per line; default: the start URLs&apos; hosts)
              <textarea className={cn(fieldClass, "mt-1 min-h-10 font-mono")} {...field("allowed_domains")} />
            </label>
            <div className="grid grid-cols-3 gap-2">
              <label className="block text-xs font-medium text-muted">Path prefix<input className={cn(fieldClass, "mt-1 font-mono")} placeholder="/docs" {...field("path_prefix")} /></label>
              <label className="block text-xs font-medium text-muted">Max pages<input type="number" min={1} max={1000} className={cn(fieldClass, "mt-1")} placeholder="50" {...field("max_pages")} /></label>
              <label className="block text-xs font-medium text-muted">Link depth<input type="number" min={0} max={5} className={cn(fieldClass, "mt-1")} placeholder="2" {...field("max_depth")} /></label>
            </div>
          </>
        )}
        {kind === "github" && (
          <>
            <label className="block text-xs font-medium text-muted">Repository<input className={cn(fieldClass, "mt-1 font-mono")} placeholder="owner/name" {...field("repository")} /></label>
            <div className="grid grid-cols-2 gap-2">
              <label className="block text-xs font-medium text-muted">Branch<input className={cn(fieldClass, "mt-1 font-mono")} placeholder="default" {...field("branch")} /></label>
              <label className="block text-xs font-medium text-muted">Folder<input className={cn(fieldClass, "mt-1 font-mono")} placeholder="docs/" {...field("path_prefix")} /></label>
            </div>
            <label className="block text-xs font-medium text-muted sm:col-span-2">
              Read-only token (optional for public repositories; stored encrypted, never shown again)
              <input type="password" autoComplete="off" className={cn(fieldClass, "mt-1 font-mono")} value={credential} maxLength={4000} onChange={(e) => setCredential(e.target.value)} />
            </label>
          </>
        )}
        {kind === "folder" && (
          <>
            <label className="block text-xs font-medium text-muted">
              Shared folder
              <select className={cn(fieldClass, "mt-1 font-mono")} {...field("root")} value={form.root ?? roots[0] ?? ""}>
                {roots.map((r) => <option key={r} value={r}>{r}</option>)}
              </select>
            </label>
            <label className="block text-xs font-medium text-muted">Subfolder<input className={cn(fieldClass, "mt-1 font-mono")} placeholder="policies" {...field("subdirectory")} /></label>
          </>
        )}
        <div className="sm:col-span-2">
          <Button type="submit" disabled={!name.trim() || create.isPending}>
            <Plus aria-hidden="true" className="h-4 w-4" />{create.isPending ? "Adding…" : "Add and sync"}
          </Button>
        </div>
      </form>
      {message && <p role={message.ok ? "status" : "alert"} className={cn("text-xs", message.ok ? "text-muted" : "text-bad")}>{message.text}</p>}
    </Card>
  );
}

function ConnectorCard({ connector, kbId }: { connector: Connector; kbId: string }) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [showItems, setShowItems] = useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: ["connectors", kbId] });
  const sync = useMutation({ mutationFn: () => send(`/api/connectors/${connector.id}/sync`, "POST"), onSuccess: refresh, onError: (e: Error) => setError(e.message) });
  const remove = useMutation({
    mutationFn: (docs: boolean) => send(`/api/connectors/${connector.id}?delete_documents=${docs}`, "DELETE"),
    onSuccess: refresh,
    onError: (e: Error) => setError(e.message),
  });
  const items = useQuery({
    queryKey: ["connector-items", connector.id, connector.last_sync?.id],
    queryFn: () => getJson<{ data: ConnectorItem[] }>(`/api/connectors/${connector.id}/items?limit=200`).then((r) => r.data),
    enabled: showItems,
  });
  const last = connector.last_sync;
  return (
    <Card className="space-y-2" aria-label={`Connector ${connector.name}`}>
      <div className="flex flex-wrap items-center gap-2">
        <CardTitle className="mr-auto">{connector.name}</CardTitle>
        <Badge tone="neutral">{KIND_LABEL[connector.kind]}</Badge>
        <Badge tone={connector.status === "ok" ? "ok" : connector.status === "failed" ? "bad" : connector.status === "syncing" ? "accent" : "neutral"}>{connector.status}</Badge>
        <Button size="sm" variant="outline" onClick={() => sync.mutate()} disabled={sync.isPending || connector.status === "syncing"}>
          <RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />{connector.status === "syncing" ? "Syncing…" : "Sync now"}
        </Button>
        <Button size="sm" variant="ghost" aria-label={`Delete ${connector.name}`} disabled={remove.isPending}
          onClick={() => {
            if (!window.confirm(`Delete ${connector.name}?`)) return;
            remove.mutate(window.confirm("Also delete the documents it synced? (Cancel keeps them.)"));
          }}>
          <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
        </Button>
      </div>
      <p className="break-all font-mono text-[11px] text-muted">{sourceLabel(connector)}{connector.credential_hint ? ` · token ${connector.credential_hint}` : ""}</p>
      <p className="text-xs text-muted" role="status">
        {connector.items ?? 0} document{connector.items === 1 ? "" : "s"}
        {last ? ` · last sync ${last.status}${last.finished_at ? ` ${new Date(last.finished_at).toLocaleString()}` : ""}: ${describeCounts(last.counts)}` : " · never synced"}
      </p>
      {last?.error_message && <p role="alert" className="text-xs text-bad">{last.error_message}</p>}
      {error && <p role="alert" className="text-xs text-bad">{error}</p>}
      <Button size="sm" variant="ghost" onClick={() => setShowItems((v) => !v)} aria-expanded={showItems}>{showItems ? "Hide items" : "Show items"}</Button>
      {showItems && items.data && (
        <ul className="max-h-72 space-y-1 overflow-auto text-xs" aria-label={`Items of ${connector.name}`}>
          {items.data.map((i) => (
            <li key={i.external_id} className="flex gap-2">
              <Badge tone={i.status === "synced" ? "ok" : i.status === "failed" ? "bad" : "neutral"}>{i.status}</Badge>
              <span className="min-w-0 flex-1 break-all font-mono">{i.external_id}</span>
              {i.detail && <span className="text-muted">{i.detail}</span>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
