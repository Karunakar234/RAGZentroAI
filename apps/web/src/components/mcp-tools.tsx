"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plug, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";

import { fieldClass } from "@/components/knowledge-bases";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { getJson, send } from "@/lib/knowledge";
import {
  agentToolName, describeServer, type LocalServer, type McpServer, type McpTool, paramsLabel, SERVER_NAME, toolPolicy,
} from "@/lib/mcp";
import { cn } from "@/lib/utils";

interface ServerList {
  data: McpServer[];
  local_servers: LocalServer[];
}

const KEY = ["mcp-servers"];

export function McpTools() {
  const servers = useQuery({ queryKey: KEY, queryFn: () => getJson<ServerList>("/api/mcp-servers") });
  return (
    <div className="space-y-6">
      {servers.isError && <p role="alert" className="text-sm text-bad">{servers.error.message}</p>}
      <AddServer local={servers.data?.local_servers ?? []} />
      {servers.data?.data.length === 0 && (
        <p className="text-sm text-muted" role="status">No MCP servers yet.</p>
      )}
      {(servers.data?.data ?? []).map((s) => <ServerCard key={s.id} server={s} />)}
    </div>
  );
}

function AddServer({ local }: { local: LocalServer[] }) {
  const qc = useQueryClient();
  const [transport, setTransport] = useState<"http" | "stdio">("http");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [commandKey, setCommandKey] = useState("");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const add = useMutation({
    mutationFn: async () => (await (await send("/api/mcp-servers", "POST", transport === "http"
      ? { name, transport, url: url.trim(), ...(token ? { token } : {}) }
      : { name, transport, command_key: commandKey || local[0]?.key })).json()) as McpServer,
    onSuccess: async (s) => {
      setMessage(s.status === "ok"
        ? { ok: true, text: `Connected ${s.name}: ${s.tools.length} tool${s.tools.length === 1 ? "" : "s"}. They ask for approval until you mark them read-only.` }
        : { ok: false, text: `Saved ${s.name}, but it could not be reached: ${s.error_message ?? "unknown error"}` });
      setName(""); setUrl(""); setToken("");
      await qc.invalidateQueries({ queryKey: KEY });
    },
    onError: (e: Error) => setMessage({ ok: false, text: e.message }),
  });
  const nameOk = SERVER_NAME.test(name);
  const ready = nameOk && (transport === "http" ? url.trim().length > 8 : local.length > 0);
  const onSubmit = (e: FormEvent) => { e.preventDefault(); setMessage(null); add.mutate(); };
  return (
    <Card className="space-y-3">
      <CardTitle>Connect an MCP server</CardTitle>
      <CardDescription>
        Remote servers are reached over Streamable HTTP (the address is checked on every request). Local servers are
        only those the platform operator configured. Tool output is treated as untrusted data.
      </CardDescription>
      <form onSubmit={onSubmit} className="grid gap-3 sm:grid-cols-2">
        <fieldset className="sm:col-span-2 flex gap-4 text-sm">
          <legend className="sr-only">Transport</legend>
          <label className="flex items-center gap-1"><input type="radio" name="transport" checked={transport === "http"} onChange={() => setTransport("http")} /> Remote (HTTP)</label>
          <label className="flex items-center gap-1"><input type="radio" name="transport" checked={transport === "stdio"} onChange={() => setTransport("stdio")} disabled={local.length === 0} /> Local (configured by the operator)</label>
        </fieldset>
        <label className="block text-xs font-medium text-muted">
          Name
          <input className={cn(fieldClass, "mt-1 font-mono")} value={name} maxLength={40} placeholder="crm"
            onChange={(e) => setName(e.target.value.toLowerCase())} aria-invalid={name !== "" && !nameOk} />
          {name !== "" && !nameOk && <span className="text-bad">Lower-case letters, digits and underscores, starting with a letter.</span>}
        </label>
        {transport === "http" ? (
          <>
            <label className="block text-xs font-medium text-muted">
              Server URL
              <input className={cn(fieldClass, "mt-1 font-mono")} value={url} maxLength={2000} placeholder="https://mcp.example.com/mcp"
                onChange={(e) => setUrl(e.target.value)} />
            </label>
            <label className="block text-xs font-medium text-muted sm:col-span-2">
              Bearer token (optional, stored encrypted, never shown again)
              <input type="password" autoComplete="off" className={cn(fieldClass, "mt-1 font-mono")} value={token} maxLength={4000}
                onChange={(e) => setToken(e.target.value)} />
            </label>
          </>
        ) : (
          <label className="block text-xs font-medium text-muted">
            Local server
            <select className={cn(fieldClass, "mt-1")} value={commandKey || local[0]?.key || ""} onChange={(e) => setCommandKey(e.target.value)}>
              {local.map((l) => <option key={l.key} value={l.key}>{l.description} ({l.key})</option>)}
            </select>
          </label>
        )}
        <div className="sm:col-span-2">
          <Button type="submit" disabled={!ready || add.isPending}>
            <Plug aria-hidden="true" className="h-4 w-4" />{add.isPending ? "Connecting…" : "Connect"}
          </Button>
        </div>
      </form>
      {message && <p role={message.ok ? "status" : "alert"} className={cn("text-xs", message.ok ? "text-muted" : "text-bad")}>{message.text}</p>}
    </Card>
  );
}

function ServerCard({ server }: { server: McpServer }) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const done = { onSuccess: async () => { setError(null); await qc.invalidateQueries({ queryKey: KEY }); }, onError: (e: Error) => setError(e.message) };
  const refresh = useMutation({ mutationFn: () => send(`/api/mcp-servers/${server.id}/refresh`, "POST"), ...done });
  const toggle = useMutation({ mutationFn: () => send(`/api/mcp-servers/${server.id}`, "PATCH", { enabled: !server.enabled }), ...done });
  const remove = useMutation({ mutationFn: () => send(`/api/mcp-servers/${server.id}`, "DELETE"), ...done });
  return (
    <Card className="space-y-3" aria-label={`MCP server ${server.name}`}>
      <div className="flex flex-wrap items-center gap-2">
        <CardTitle className="mr-auto font-mono">{server.name}</CardTitle>
        <Badge tone={server.status === "ok" ? "ok" : server.status === "failed" ? "bad" : "neutral"}>{server.status === "ok" ? "connected" : server.status}</Badge>
        <Badge tone="neutral">{server.transport === "http" ? "remote" : "local"}</Badge>
        <label className="flex items-center gap-1 text-xs">
          <input type="checkbox" checked={server.enabled} onChange={() => toggle.mutate()} disabled={toggle.isPending} /> Enabled
        </label>
        <Button size="sm" variant="outline" onClick={() => refresh.mutate()} disabled={refresh.isPending}>
          <RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />{refresh.isPending ? "Refreshing…" : "Refresh tools"}
        </Button>
        <Button size="sm" variant="ghost" aria-label={`Remove ${server.name}`} disabled={remove.isPending}
          onClick={() => { if (window.confirm(`Remove ${server.name} and its tools?`)) remove.mutate(); }}>
          <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
        </Button>
      </div>
      <p className="text-xs text-muted">
        {server.url ?? server.command_key}{server.token_hint ? ` · token ${server.token_hint}` : ""}
        {server.server_info.name ? ` · ${server.server_info.name}${server.server_info.version ? ` ${server.server_info.version}` : ""}` : ""}
      </p>
      <p className={cn("text-xs", server.status === "failed" ? "text-bad" : "text-muted")} role="status">{describeServer(server)}</p>
      {error && <p role="alert" className="text-xs text-bad">{error}</p>}
      <ul className="space-y-2">{server.tools.map((t) => <ToolRow key={t.id} tool={t} server={server.name} />)}</ul>
    </Card>
  );
}

function ToolRow({ tool, server }: { tool: McpTool; server: string }) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const update = useMutation({
    mutationFn: (body: { enabled?: boolean; read_only?: boolean }) => send(`/api/mcp-tools/${tool.id}`, "PATCH", body),
    onSuccess: async () => { setError(null); await qc.invalidateQueries({ queryKey: KEY }); },
    onError: (e: Error) => setError(e.message),
  });
  const policy = toolPolicy(tool);
  return (
    <li className="rounded-xl border border-glass-border p-3 text-sm" aria-label={`Tool ${tool.name}`}>
      <div className="flex flex-wrap items-center gap-2">
        <code className="font-mono font-medium">{tool.name}</code>
        <Badge tone={policy === "runs freely" ? "ok" : policy === "asks first" ? "warn" : "neutral"}>{policy}</Badge>
        {tool.annotations.readOnlyHint && !tool.read_only && (
          <span className="text-[11px] text-muted" title="Servers can claim anything; it is not trusted">server says read-only</span>
        )}
        <label className="ml-auto flex items-center gap-1 text-xs">
          <input type="checkbox" checked={tool.enabled} disabled={update.isPending} onChange={() => update.mutate({ enabled: !tool.enabled })} /> On
        </label>
        <label className="flex items-center gap-1 text-xs">
          <input type="checkbox" checked={tool.read_only} disabled={update.isPending || !tool.enabled}
            onChange={() => {
              if (tool.read_only || window.confirm(`Let agents run ${tool.name} without asking? Only do this if it cannot send, change, delete or spend anything.`)) {
                update.mutate({ read_only: !tool.read_only });
              }
            }} />
          <ShieldCheck aria-hidden="true" className="h-3 w-3" /> Read-only
        </label>
      </div>
      {tool.description && <p className="mt-1 text-xs text-muted">{tool.description}</p>}
      <p className="mt-1 font-mono text-[11px] text-muted">{agentToolName(server, tool.name)}({paramsLabel(tool.input_schema)})</p>
      {error && <p role="alert" className="text-xs text-bad">{error}</p>}
    </li>
  );
}
