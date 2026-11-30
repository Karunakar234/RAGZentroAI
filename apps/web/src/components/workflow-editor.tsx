"use client";

import "@xyflow/react/dist/style.css";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Background, type Connection, Controls, type Edge, Handle, type Node, type NodeChangeset, type NodeProps, Position, ReactFlow,
} from "@xyflow/react";
import { Play, Plus, Rocket, Save, Trash2, Undo2, Unlink } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { type FormEvent, use, useMemo, useState } from "react";

import { fetchKnowledgeBases, fieldClass } from "@/components/knowledge-bases";
import { fetchModels } from "@/components/playground";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { RunView, StatusBadge } from "@/components/workflows";
import { getJson, send } from "@/lib/knowledge";
import { readProblem } from "@/lib/models";
import { cn } from "@/lib/utils";
import {
  addNode, CATALOG, connect, CRON_PRESETS, disconnect, type FieldSpec, formatMap, type Graph, moveNode, NODE_TYPES, type NodeType,
  parseMap, type Problem, problemsByNode, removeNode, type Run, setConfig, type Trigger, type WfNode, type Workflow,
} from "@/lib/workflows";

type FlowData = { node: WfNode; problems: string[]; running?: string };

function WfNodeView({ data, selected }: NodeProps<Node<FlowData>>) {
  const { node, problems } = data;
  const spec = CATALOG[node.type];
  return (
    <div className={cn("glass min-w-40 rounded-xl px-3 py-2 text-xs", selected && "ring-2 ring-accent", problems.length > 0 && "border-bad/60")}>
      {node.type !== "trigger" && <Handle type="target" position={Position.Top} />}
      <p className="font-semibold">{spec.label}</p>
      <p className="text-muted">{node.id}</p>
      {problems.length > 0 && <p className="mt-1 text-bad">{problems.length} problem{problems.length === 1 ? "" : "s"}</p>}
      <div className="mt-1 flex justify-between gap-2">
        {spec.handles.map((h, i) => (
          <div key={h} className="relative pb-2 text-[10px] text-muted">
            {spec.handles.length > 1 ? h : ""}
            <Handle type="source" id={h} position={Position.Bottom} style={{ left: spec.handles.length > 1 ? `${(i + 0.5) * 50}%` : "50%" }} />
          </div>
        ))}
      </div>
    </div>
  );
}

const nodeTypes = { wf: WfNodeView };

export function WorkflowEditor({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const qc = useQueryClient();
  const search = useSearchParams();
  const wf = useQuery({ queryKey: ["workflow", id], queryFn: () => getJson<Workflow>(`/api/workflows/${id}`) });
  const kbs = useQuery({ queryKey: ["knowledge-bases"], queryFn: fetchKnowledgeBases });
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  const [edits, setEdits] = useState<{ base: string; graph: Graph } | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [problems, setProblems] = useState<Problem[] | null>(null);
  const [runId, setRunId] = useState<string | null>(search.get("run"));

  const draft = wf.data?.draft ?? null;
  const baseKey = draft ? `${draft.id}:${draft.created_at}` : "";
  const graph: Graph = edits && edits.base === baseKey ? edits.graph : (draft?.graph ?? { nodes: [], edges: [] });
  const dirty = Boolean(edits && edits.base === baseKey);
  const shownProblems = problems ?? wf.data?.problems ?? [];
  const byNode = problemsByNode(shownProblems);
  const update = (g: Graph) => { setEdits({ base: baseKey, graph: g }); setMessage(null); };

  const save = useMutation({
    mutationFn: async () => {
      const res = await fetch(`/api/workflows/${id}/draft`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ graph }) });
      if (!res.ok) throw new Error(await readProblem(res));
      return (await res.json()) as { problems: Problem[] };
    },
    onSuccess: async (r) => {
      setProblems(r.problems);
      setEdits(null);
      setMessage(r.problems.length ? `Saved with ${r.problems.length} problem${r.problems.length === 1 ? "" : "s"}.` : "Saved. The draft is valid.");
      await qc.invalidateQueries({ queryKey: ["workflow", id] });
    },
  });
  const publish = useMutation({
    mutationFn: async (note: string) => {
      const res = await fetch(`/api/workflows/${id}/publish`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: note || null }) });
      if (!res.ok) throw new Error(await readProblem(res));
      return (await res.json()) as { version: number };
    },
    onSuccess: async (v) => { setMessage(`Published version ${v.version}.`); setProblems(null); await qc.invalidateQueries({ queryKey: ["workflow", id] }); },
  });
  const run = useMutation({
    mutationFn: async ({ input, test }: { input: Record<string, unknown>; test: boolean }) => {
      const res = await fetch(`/api/workflows/${id}/runs`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ input, test, trigger: "manual" }) });
      if (!res.ok) throw new Error(await readProblem(res));
      return (await res.json()) as Run;
    },
    onSuccess: (r) => setRunId(r.id),
  });

  const flowNodes: Node<FlowData>[] = useMemo(() => graph.nodes.map((n) => ({
    id: n.id, type: "wf", position: n.position, selected: n.id === selected,
    data: { node: n, problems: byNode.get(n.id) ?? [] },
    ariaLabel: `${CATALOG[n.type].label} ${n.id}`,
  })), [graph.nodes, selected, byNode]);
  const flowEdges: Edge[] = useMemo(() => graph.edges.map((e) => ({
    id: `${e.source}-${e.handle}-${e.target}`, source: e.source, sourceHandle: e.handle, target: e.target,
    label: e.handle === "out" ? undefined : e.handle,
  })), [graph.edges]);

  function onNodesChange(changeset: NodeChangeset<Node<FlowData>>) {
    let g = graph;
    for (const c of changeset.toArray()) {
      if (c.type === "position" && c.position) g = moveNode(g, c.id, c.position);
      if (c.type === "select" && c.selected) setSelected(c.id);
      if (c.type === "remove") g = removeNode(g, c.id);
    }
    if (g !== graph) update(g);
  }

  function onConnect(c: Connection) {
    const result = connect(graph, c.source, c.sourceHandle ?? "out", c.target);
    if (typeof result === "string") setMessage(result);
    else update(result);
  }

  if (wf.isError) return <p role="alert" className="text-sm text-bad">{wf.error.message}</p>;
  if (!wf.data) return <p className="text-sm text-muted">Loading…</p>;
  const node = graph.nodes.find((n) => n.id === selected) ?? null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">{wf.data.name}</h1>
        {draft && <Badge>draft v{draft.version}</Badge>}
        {dirty && <Badge tone="warn">unsaved changes</Badge>}
        <div className="ml-auto flex flex-wrap gap-2">
          <Button onClick={() => save.mutate()} disabled={save.isPending || !draft}><Save aria-hidden="true" className="h-4 w-4" /> Save draft</Button>
          <Button variant="outline" disabled={publish.isPending || dirty || shownProblems.length > 0 || !draft}
            title={dirty ? "Save first" : shownProblems.length ? "Fix the problems first" : undefined}
            onClick={() => { const note = window.prompt("What changed in this version? (optional)") ?? ""; publish.mutate(note); }}>
            <Rocket aria-hidden="true" className="h-4 w-4" /> Publish
          </Button>
        </div>
      </div>
      {wf.data.description && <p className="text-sm text-muted">{wf.data.description}</p>}
      {(message || save.isError || publish.isError) && (
        <p role="status" className={cn("text-sm", save.isError || publish.isError ? "text-bad" : "text-muted")}>
          {save.isError ? save.error.message : publish.isError ? publish.error.message : message}
        </p>
      )}

      <div className="grid gap-4 xl:grid-cols-[1fr_22rem]">
        <Card className="h-[32rem] p-0" role="region" aria-label="Canvas">
          <ReactFlow nodes={flowNodes} edges={flowEdges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} onConnect={onConnect}
            onEdgesDelete={(es) => update(es.reduce((g, e) => disconnect(g, { source: e.source, target: e.target, handle: e.sourceHandle ?? "out" }), graph))}
            fitView proOptions={{ hideAttribution: true }} deleteKeyCode={["Delete", "Backspace"]}
            ariaLabelConfig={{ "node.a11yDescription.default": "Press Enter to select this node; use the panel to edit it." }}>
            <Background />
            <Controls />
          </ReactFlow>
        </Card>
        <div className="space-y-4">
          <NodePanel graph={graph} node={node} problems={node ? byNode.get(node.id) ?? [] : []} onSelect={setSelected} onChange={update}
            kbs={(kbs.data ?? []).map((k) => ({ id: k.id, name: k.name }))}
            models={(models.data?.data ?? []).filter((m) => m.capabilities.chat).map((m) => m.id)} />
          {(byNode.get(null)?.length ?? 0) > 0 && (
            <Card role="region" aria-label="Workflow problems">
              <CardTitle className="text-sm">Problems</CardTitle>
              <ul className="mt-2 list-disc pl-5 text-xs text-bad">{byNode.get(null)!.map((p) => <li key={p}>{p}</li>)}</ul>
            </Card>
          )}
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <TestRun disabled={dirty} onRun={(input, test) => run.mutate({ input, test })} error={run.isError ? run.error.message : null} pending={run.isPending}
          published={wf.data.versions.some((v) => v.state === "published")} />
        {runId && <RunView runId={runId} onClose={() => setRunId(null)} />}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Versions wf={wf.data} onRolledBack={async () => { setEdits(null); await qc.invalidateQueries({ queryKey: ["workflow", id] }); }} />
        <Triggers wf={wf.data} />
      </div>
      <RecentRuns workflowId={id} onOpen={setRunId} />
    </div>
  );
}

function NodePanel({ graph, node, problems, onSelect, onChange, kbs, models }: {
  graph: Graph; node: WfNode | null; problems: string[]; onSelect: (id: string | null) => void; onChange: (g: Graph) => void;
  kbs: { id: string; name: string }[]; models: string[];
}) {
  const [type, setType] = useState<NodeType>("answer");
  const [handle, setHandle] = useState("");
  const [target, setTarget] = useState("");
  const [error, setError] = useState<string | null>(null);

  function add() {
    const g = addNode(graph, type);
    onChange(g);
    onSelect(g.nodes.at(-1)!.id);
  }

  function link(e: FormEvent) {
    e.preventDefault();
    if (!node) return;
    const h = handle || CATALOG[node.type].handles[0];
    const result = connect(graph, node.id, h, target);
    if (typeof result === "string") setError(result);
    else { setError(null); onChange(result); setTarget(""); }
  }

  return (
    <Card className="space-y-3" role="region" aria-label="Nodes">
      <div className="flex items-end gap-2">
        <label className="block min-w-0 flex-1 text-xs font-medium text-muted">Add a node
          <select className={cn(fieldClass, "mt-1")} value={type} onChange={(e) => setType(e.target.value as NodeType)}>
            {NODE_TYPES.filter((t) => t !== "trigger" || !graph.nodes.some((n) => n.type === "trigger")).map((t) => <option key={t} value={t}>{CATALOG[t].label}</option>)}
          </select>
        </label>
        <Button variant="outline" onClick={add}><Plus aria-hidden="true" className="h-4 w-4" /> Add</Button>
      </div>
      <div>
        <p className="text-xs font-medium text-muted">Nodes</p>
        <ul className="mt-1 flex flex-wrap gap-1" aria-label="Node list">
          {graph.nodes.map((n) => (
            <li key={n.id}>
              <button type="button" onClick={() => onSelect(n.id)} aria-pressed={n.id === node?.id}
                className={cn("rounded-lg border border-glass-border px-2 py-0.5 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                  n.id === node?.id ? "bg-glass-strong text-fg" : "text-muted hover:text-fg")}>{n.id}</button>
            </li>
          ))}
        </ul>
      </div>
      {node && (
        <div className="space-y-3 border-t border-glass-border pt-3" role="group" aria-label={`Settings of ${node.id}`}>
          <div className="flex items-center gap-2">
            <p className="font-medium">{CATALOG[node.type].label} <span className="text-xs text-muted">{node.id}</span></p>
            <Button variant="ghost" size="icon" className="ml-auto" aria-label={`Delete node ${node.id}`}
              onClick={() => { onChange(removeNode(graph, node.id)); onSelect(null); }}>
              <Trash2 aria-hidden="true" className="h-4 w-4" />
            </Button>
          </div>
          <p className="text-xs text-muted">{CATALOG[node.type].help}</p>
          {problems.length > 0 && <ul className="list-disc pl-5 text-xs text-bad" aria-label="Node problems">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
          {CATALOG[node.type].fields.map((f) => (
            <ConfigField key={f.key} field={f} value={node.config[f.key]} kbs={kbs} models={models}
              onChange={(v) => onChange(setConfig(graph, node.id, f.key, v))} />
          ))}
          {CATALOG[node.type].handles.length > 0 && (
            <form onSubmit={link} className="space-y-2" aria-label={`Connect ${node.id}`}>
              <p className="text-xs font-medium text-muted">Connections</p>
              <ul className="space-y-1 text-xs">
                {graph.edges.filter((e) => e.source === node.id).map((e) => (
                  <li key={`${e.handle}-${e.target}`} className="flex items-center gap-2">
                    <span>{e.handle !== "out" ? `${e.handle} → ` : "→ "}{e.target}</span>
                    <Button type="button" variant="ghost" size="icon" className="h-6 w-6" aria-label={`Remove connection ${node.id} ${e.handle} to ${e.target}`}
                      onClick={() => onChange(disconnect(graph, e))}><Unlink aria-hidden="true" className="h-3.5 w-3.5" /></Button>
                  </li>
                ))}
              </ul>
              <div className="flex gap-2">
                {CATALOG[node.type].handles.length > 1 && (
                  <select aria-label="Output" className={cn(fieldClass, "w-28")} value={handle || CATALOG[node.type].handles[0]} onChange={(e) => setHandle(e.target.value)}>
                    {CATALOG[node.type].handles.map((h) => <option key={h} value={h}>{h}</option>)}
                  </select>
                )}
                <select aria-label="Connect to" className={cn(fieldClass, "min-w-0 flex-1")} value={target} onChange={(e) => setTarget(e.target.value)}>
                  <option value="">Connect to…</option>
                  {graph.nodes.filter((n) => n.id !== node.id && n.type !== "trigger").map((n) => <option key={n.id} value={n.id}>{n.id}</option>)}
                </select>
                <Button type="submit" variant="outline" disabled={!target}>Connect</Button>
              </div>
              {error && <p role="alert" className="text-xs text-bad">{error}</p>}
            </form>
          )}
        </div>
      )}
      {!node && <CardDescription>Select a node on the canvas or in the list to edit it. Expressions read <code>input</code> and earlier nodes as <code>nodes.&lt;id&gt;</code>; text fields use <code>{"{{ … }}"}</code>.</CardDescription>}
    </Card>
  );
}

function ConfigField({ field, value, onChange, kbs, models }: {
  field: FieldSpec; value: unknown; onChange: (v: unknown) => void; kbs: { id: string; name: string }[]; models: string[];
}) {
  const label = `${field.label}${field.required ? " *" : ""}`;
  const text = typeof value === "string" ? value : "";
  switch (field.kind) {
    case "kb":
      return (
        <label className="block text-xs font-medium text-muted">{label}
          <select className={cn(fieldClass, "mt-1")} value={text} onChange={(e) => onChange(e.target.value)}>
            <option value="">Choose…</option>
            {kbs.map((k) => <option key={k.id} value={k.id}>{k.name}</option>)}
            {text && !kbs.some((k) => k.id === text) && <option value={text}>{text} (not found)</option>}
          </select>
        </label>
      );
    case "model":
      return (
        <label className="block text-xs font-medium text-muted">{label}
          <select className={cn(fieldClass, "mt-1")} value={text} onChange={(e) => onChange(e.target.value)}>
            <option value="">Choose…</option>
            {models.map((m) => <option key={m} value={m}>{m}</option>)}
            {text && !models.includes(text) && <option value={text}>{text} (not reachable now)</option>}
          </select>
        </label>
      );
    case "number":
      return (
        <label className="block text-xs font-medium text-muted">{label}
          <input type="number" min={1} max={20} className={cn(fieldClass, "mt-1")} value={typeof value === "number" ? value : ""}
            onChange={(e) => onChange(e.target.value ? Number(e.target.value) : undefined)} />
        </label>
      );
    case "bool":
      return <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked || undefined)} /> {label}</label>;
    case "map":
      return (
        <label className="block text-xs font-medium text-muted">{label}
          <textarea rows={3} className={cn(fieldClass, "mt-1 font-mono")} defaultValue={formatMap(value)}
            onBlur={(e) => { const m = parseMap(e.target.value); onChange(Object.keys(m).length ? m : undefined); }} />
        </label>
      );
    case "list":
      return (
        <label className="block text-xs font-medium text-muted">{label}
          <input className={cn(fieldClass, "mt-1")} defaultValue={Array.isArray(value) ? value.join(", ") : ""}
            onBlur={(e) => { const xs = e.target.value.split(",").map((s) => s.trim()).filter(Boolean); onChange(xs.length ? xs : undefined); }} />
        </label>
      );
    default:
      return (
        <label className="block text-xs font-medium text-muted">{label}
          <textarea rows={field.kind === "template" ? 3 : 2} className={cn(fieldClass, "mt-1", field.kind === "expr" && "font-mono")} value={text}
            maxLength={field.kind === "expr" ? 1000 : 8000} onChange={(e) => onChange(e.target.value)} />
        </label>
      );
  }
}

function TestRun({ onRun, disabled, pending, error, published }: {
  onRun: (input: Record<string, unknown>, test: boolean) => void; disabled: boolean; pending: boolean; error: string | null; published: boolean;
}) {
  const [text, setText] = useState("{}");
  const [parseError, setParseError] = useState<string | null>(null);
  function go(test: boolean) {
    try {
      const value = JSON.parse(text) as unknown;
      if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("not an object");
      setParseError(null);
      onRun(value as Record<string, unknown>, test);
    } catch {
      setParseError("The input must be a JSON object, e.g. {\"question\": \"…\"}.");
    }
  }
  return (
    <Card className="space-y-2" role="region" aria-label="Test run">
      <CardTitle className="text-base">Run</CardTitle>
      <label className="block text-xs font-medium text-muted">Input (JSON)
        <textarea rows={4} className={cn(fieldClass, "mt-1 font-mono")} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      {(parseError || error) && <p role="alert" className="text-xs text-bad">{parseError ?? error}</p>}
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => go(true)} disabled={disabled || pending} title={disabled ? "Save the draft first" : undefined}>
          <Play aria-hidden="true" className="h-4 w-4" /> Test the draft
        </Button>
        <Button variant="outline" onClick={() => go(false)} disabled={pending || !published}>Run published version</Button>
      </div>
      <p className="text-xs text-muted">Runs continue in the background if you leave this page. Budgets: 50 steps, 40 model calls, 200,000 tokens, 15 minutes.</p>
    </Card>
  );
}

function Versions({ wf, onRolledBack }: { wf: Workflow; onRolledBack: () => Promise<void> }) {
  const [compare, setCompare] = useState<{ from: number; to: number } | null>(null);
  const diff = useQuery({
    queryKey: ["workflow-diff", wf.id, compare?.from, compare?.to],
    queryFn: () => getJson<Record<string, unknown>>(`/api/workflows/${wf.id}/diff?from=${compare!.from}&to=${compare!.to}`),
    enabled: Boolean(compare),
  });
  const rollback = useMutation({ mutationFn: (version: number) => send(`/api/workflows/${wf.id}/rollback`, "POST", { version }), onSuccess: onRolledBack });
  const versions = wf.versions;
  return (
    <Card className="space-y-2" role="region" aria-label="Versions">
      <CardTitle className="text-base">Versions</CardTitle>
      <ol className="space-y-1 text-sm">
        {versions.map((v, i) => (
          <li key={v.id} className="flex flex-wrap items-center gap-2">
            <span className="font-medium">v{v.version}</span>
            <Badge tone={v.state === "published" ? "ok" : "neutral"}>{v.state}</Badge>
            <span className="truncate text-xs text-muted">{v.note ?? ""}</span>
            {versions[i + 1] && (
              <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setCompare({ from: versions[i + 1].version, to: v.version })}>
                Changes from v{versions[i + 1].version}
              </Button>
            )}
            {v.state === "published" && (
              <Button size="sm" variant="ghost" aria-label={`Restore v${v.version} into the draft`} disabled={rollback.isPending}
                onClick={() => { if (window.confirm(`Replace the draft with v${v.version}?`)) rollback.mutate(v.version); }}>
                <Undo2 aria-hidden="true" className="h-3.5 w-3.5" /> Restore
              </Button>
            )}
          </li>
        ))}
      </ol>
      {compare && diff.data && (
        <div className="rounded-lg bg-glass-strong p-2 text-xs" role="region" aria-label="Version changes">
          <p className="font-medium">v{compare.from} → v{compare.to}</p>
          {(["nodes_added", "nodes_removed", "nodes_changed", "edges_added", "edges_removed"] as const).map((k) => {
            const xs = (diff.data[k] as unknown[]) ?? [];
            return xs.length ? <p key={k}>{k.replace("_", " ")}: {xs.map((x) => (Array.isArray(x) ? x.join(" → ") : String(x))).join(", ")}</p> : null;
          })}
        </div>
      )}
    </Card>
  );
}

function Triggers({ wf }: { wf: Workflow }) {
  const qc = useQueryClient();
  const [cron, setCron] = useState(CRON_PRESETS[0].cron);
  const [secret, setSecret] = useState<Trigger | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["workflow", wf.id] });
  const add = useMutation({
    mutationFn: async (body: Record<string, unknown>) => (await (await send(`/api/workflows/${wf.id}/triggers`, "POST", body)).json()) as Trigger,
    onSuccess: async (t) => { if (t.secret) setSecret(t); await refresh(); },
  });
  const toggle = useMutation({ mutationFn: (t: Trigger) => send(`/api/workflow-triggers/${t.id}`, "PATCH", { enabled: !t.enabled }), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (t: Trigger) => send(`/api/workflow-triggers/${t.id}`, "DELETE"), onSuccess: refresh });
  return (
    <Card className="space-y-3" role="region" aria-label="Triggers">
      <CardTitle className="text-base">Triggers</CardTitle>
      <CardDescription>Schedules and webhooks run the latest published version.</CardDescription>
      <ul className="space-y-1 text-sm">
        {wf.triggers.map((t) => (
          <li key={t.id} className="flex flex-wrap items-center gap-2">
            <Badge tone={t.enabled ? "ok" : "neutral"}>{t.kind}</Badge>
            <span className="text-xs">{t.kind === "schedule" ? `${t.cron} (UTC)` : "signed webhook"}</span>
            {t.next_run_at && t.enabled && <span className="text-xs text-muted">next {new Date(t.next_run_at).toLocaleString()}</span>}
            <Button size="sm" variant="ghost" className="ml-auto" onClick={() => toggle.mutate(t)}>{t.enabled ? "Pause" : "Resume"}</Button>
            <Button size="icon" variant="ghost" aria-label={`Delete ${t.kind} trigger`} onClick={() => { if (window.confirm("Delete this trigger?")) remove.mutate(t); }}>
              <Trash2 aria-hidden="true" className="h-4 w-4" />
            </Button>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-end gap-2">
        <label className="block text-xs font-medium text-muted">Schedule (cron, UTC)
          <input list="cron-presets" className={cn(fieldClass, "mt-1 w-40 font-mono")} value={cron} onChange={(e) => setCron(e.target.value)} />
          <datalist id="cron-presets">{CRON_PRESETS.map((p) => <option key={p.cron} value={p.cron}>{p.label}</option>)}</datalist>
        </label>
        <Button variant="outline" onClick={() => add.mutate({ kind: "schedule", cron })} disabled={add.isPending}>Add schedule</Button>
        <Button variant="outline" onClick={() => add.mutate({ kind: "webhook" })} disabled={add.isPending}>Add webhook</Button>
      </div>
      {add.isError && <p role="alert" className="text-xs text-bad">{add.error.message}</p>}
      {secret && (
        <div className="space-y-1 rounded-lg border border-ok/40 p-2 text-xs" role="region" aria-label="Webhook secret">
          <p className="font-medium">Copy the signing secret now; it is not shown again.</p>
          <code className="block break-all" aria-label="Signing secret">{secret.secret}</code>
          <p>POST JSON to <code className="break-all">{`<gateway>/api/v1/hooks/<organization id>/${secret.id}`}</code> with headers
            <code> X-Ragz-Timestamp</code> (unix seconds) and <code>X-Ragz-Signature: sha256=HMAC_SHA256(secret, timestamp + &quot;.&quot; + body)</code>.</p>
          <Button size="sm" variant="ghost" onClick={() => setSecret(null)}>I have stored it</Button>
        </div>
      )}
    </Card>
  );
}

function RecentRuns({ workflowId, onOpen }: { workflowId: string; onOpen: (id: string) => void }) {
  const runs = useQuery({
    queryKey: ["workflow-runs", workflowId],
    queryFn: () => getJson<{ data: Run[] }>(`/api/workflow-runs?workflow_id=${workflowId}`).then((r) => r.data),
    refetchInterval: 3000,
  });
  return (
    <Card>
      <CardTitle className="text-sm">Runs of this workflow</CardTitle>
      {runs.data?.length === 0 && <p className="mt-2 text-xs text-muted">No runs yet.</p>}
      <ul className="mt-2 space-y-1 text-sm" aria-label="Workflow runs">
        {(runs.data ?? []).slice(0, 20).map((r) => (
          <li key={r.id} className="flex items-center gap-2">
            <button type="button" className="text-accent underline" onClick={() => onOpen(r.id)}>{new Date(r.created_at).toLocaleString()}</button>
            <span className="text-xs text-muted">{r.trigger}</span>
            <StatusBadge status={r.status} />
          </li>
        ))}
      </ul>
    </Card>
  );
}
