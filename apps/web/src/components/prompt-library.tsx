"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MessagesSquare, Plus, Save, Trash2 } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useState } from "react";

import { fieldClass } from "@/components/knowledge-bases";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { getJson, send } from "@/lib/knowledge";
import { cn } from "@/lib/utils";
import { type PromptDetail, type PromptSummary, renderPreview, templateProblem, templateVariables } from "@/lib/workspace";

/** The chat page picks this up once and clears it (a rendered prompt to send). */
export const DRAFT_KEY = "ragz-chat-draft";

export function PromptLibrary() {
  const qc = useQueryClient();
  const params = useSearchParams();
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(params.get("new") === "1");
  const list = useQuery({
    queryKey: ["prompts", q],
    queryFn: () => getJson<{ data: PromptSummary[] }>(`/api/prompts${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ""}`).then((r) => r.data),
  });

  return (
    <div className="grid gap-6 lg:grid-cols-[18rem_1fr]">
      <Card className="h-fit space-y-3">
        <Button className="w-full" onClick={() => { setCreating(true); setSelected(null); }}>
          <Plus aria-hidden="true" className="h-4 w-4" /> New prompt
        </Button>
        <input aria-label="Search prompts" className={fieldClass} placeholder="Search prompts" value={q} onChange={(e) => setQ(e.target.value)} />
        {list.isError && <p role="alert" className="text-xs text-bad">{list.error.message}</p>}
        {list.data?.length === 0 && <p className="text-xs text-muted">{q ? "No prompt matches." : "No prompts yet."}</p>}
        <ul className="space-y-1" aria-label="Prompts">
          {(list.data ?? []).map((p) => (
            <li key={p.id}>
              <button type="button" onClick={() => { setSelected(p.id); setCreating(false); }} aria-current={p.id === selected ? "true" : undefined}
                className={cn("w-full rounded-lg px-2 py-1.5 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                  p.id === selected ? "bg-glass-strong text-fg" : "text-muted hover:bg-glass-strong hover:text-fg")}>
                <span className="block truncate">{p.name}</span>
                <span className="block text-xs text-muted">v{p.version} · {p.variables.length} variable{p.variables.length === 1 ? "" : "s"}</span>
              </button>
            </li>
          ))}
        </ul>
      </Card>
      <div className="space-y-4">
        {creating && <PromptForm onCreated={async (id) => { await qc.invalidateQueries({ queryKey: ["prompts"] }); setCreating(false); setSelected(id); }} />}
        {!creating && selected && <PromptEditor id={selected} onDeleted={async () => { setSelected(null); await qc.invalidateQueries({ queryKey: ["prompts"] }); }} />}
        {!creating && !selected && (
          <Card>
            <CardTitle>Reusable prompts</CardTitle>
            <CardDescription>
              Save questions you ask often as templates with {"{{variables}}"}. Every change is a new version, and chat,
              agents and the API can use any version. A template is sent as your own message, so it cannot change the
              platform&apos;s rules.
            </CardDescription>
          </Card>
        )}
      </div>
    </div>
  );
}

function PromptForm({ onCreated }: { onCreated: (id: string) => Promise<void> }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [template, setTemplate] = useState("");
  const problem = template ? templateProblem(template) : null;
  const create = useMutation({
    mutationFn: async () => (await (await send("/api/prompts", "POST", { name: name.trim(), description: description.trim() || null, template })).json()) as PromptSummary,
    onSuccess: (p) => onCreated(p.id),
  });
  function submit(e: FormEvent) {
    e.preventDefault();
    if (name.trim() && template.trim() && !problem) create.mutate();
  }
  return (
    <Card className="space-y-3">
      <CardTitle className="text-base">New prompt</CardTitle>
      <form onSubmit={submit} className="space-y-3" aria-label="New prompt">
        <label className="block text-xs font-medium text-muted">Name
          <input className={cn(fieldClass, "mt-1")} maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="block text-xs font-medium text-muted">Description
          <input className={cn(fieldClass, "mt-1")} maxLength={500} value={description} onChange={(e) => setDescription(e.target.value)} />
        </label>
        <TemplateField value={template} onChange={setTemplate} />
        {problem && <p className="text-xs text-bad">{problem}</p>}
        {create.isError && <p role="alert" className="text-xs text-bad">{create.error.message}</p>}
        <Button type="submit" disabled={!name.trim() || !template.trim() || Boolean(problem) || create.isPending}>
          <Save aria-hidden="true" className="h-4 w-4" /> Save version 1
        </Button>
      </form>
    </Card>
  );
}

function TemplateField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const vars = templateVariables(value);
  return (
    <label className="block text-xs font-medium text-muted">Template
      <textarea aria-label="Template" rows={6} maxLength={8000} className={cn(fieldClass, "mt-1 resize-y font-mono")} value={value}
        onChange={(e) => onChange(e.target.value)} placeholder="e.g. What does our {{policy}} policy say about {{product}}?" />
      <span className="mt-1 block">{vars.length ? <>Variables: {vars.map((v) => <Badge key={v} className="mr-1">{v}</Badge>)}</> : "No variables."}</span>
    </label>
  );
}

function PromptEditor({ id, onDeleted }: { id: string; onDeleted: () => Promise<void> }) {
  const qc = useQueryClient();
  const router = useRouter();
  const detail = useQuery({ queryKey: ["prompt", id], queryFn: () => getJson<PromptDetail>(`/api/prompts/${id}`) });
  const [draft, setDraft] = useState<{ id: string; text: string } | null>(null);
  const [note, setNote] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [version, setVersion] = useState<number | null>(null);

  const p = detail.data;
  const template = draft?.id === id ? draft.text : (p?.template ?? "");
  const shown = p?.versions.find((v) => v.version === version) ?? p?.versions[0];
  const problem = templateProblem(template);
  const changed = Boolean(p) && template !== p?.template;

  const save = useMutation({
    mutationFn: () => send(`/api/prompts/${id}/versions`, "POST", { template, note: note.trim() || null }),
    onSuccess: async () => {
      setDraft(null);
      setNote("");
      await qc.invalidateQueries({ queryKey: ["prompt", id] });
      await qc.invalidateQueries({ queryKey: ["prompts"] });
    },
  });
  const remove = useMutation({ mutationFn: () => send(`/api/prompts/${id}`, "DELETE"), onSuccess: onDeleted });
  const render = useMutation({
    mutationFn: async () => ((await (await send(`/api/prompts/${id}/render`, "POST", { version: shown?.version, variables: values })).json()) as { text: string }).text,
  });

  if (detail.isError) return <p role="alert" className="text-sm text-bad">{detail.error.message}</p>;
  if (!p || !shown) return <p className="text-sm text-muted">Loading…</p>;

  function askInChat(text: string) {
    try {
      sessionStorage.setItem(DRAFT_KEY, text);
    } catch {
      /* storage unavailable: the chat simply opens empty */
    }
    router.push("/chat");
  }

  return (
    <>
      <Card className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle className="text-base">{p.name}</CardTitle>
          <Badge tone="accent">v{p.version}</Badge>
          <Button variant="ghost" size="icon" className="ml-auto" aria-label={`Delete prompt ${p.name}`} disabled={remove.isPending}
            onClick={() => { if (window.confirm("Delete this prompt and all its versions?")) remove.mutate(); }}>
            <Trash2 aria-hidden="true" className="h-4 w-4" />
          </Button>
        </div>
        {p.description && <CardDescription>{p.description}</CardDescription>}
        <TemplateField value={template} onChange={(text) => setDraft({ id, text })} />
        {changed && problem && <p className="text-xs text-bad">{problem}</p>}
        {changed && (
          <div className="flex flex-wrap items-end gap-2">
            <label className="block min-w-0 flex-1 text-xs font-medium text-muted">What changed (optional)
              <input className={cn(fieldClass, "mt-1")} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />
            </label>
            <Button onClick={() => save.mutate()} disabled={Boolean(problem) || save.isPending}><Save aria-hidden="true" className="h-4 w-4" /> Save as v{p.version! + 1}</Button>
          </div>
        )}
        {save.isError && <p role="alert" className="text-xs text-bad">{save.error.message}</p>}
      </Card>

      <Card className="space-y-3" role="region" aria-label="Try the prompt">
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle className="text-base">Try it</CardTitle>
          <label className="ml-auto text-xs text-muted">Version
            <select className={cn(fieldClass, "ml-2 inline-block w-auto")} value={shown.version} onChange={(e) => setVersion(Number(e.target.value))}>
              {p.versions.map((v) => <option key={v.version} value={v.version}>v{v.version}{v.note ? ` · ${v.note}` : ""}</option>)}
            </select>
          </label>
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          {shown.variables.map((v) => (
            <label key={v} className="block text-xs font-medium text-muted">{v}
              <input className={cn(fieldClass, "mt-1")} maxLength={2000} value={values[v] ?? ""} onChange={(e) => setValues({ ...values, [v]: e.target.value })} />
            </label>
          ))}
        </div>
        <pre className="whitespace-pre-wrap rounded-lg bg-glass-strong p-2 text-xs" aria-label="Preview">{renderPreview(shown.template, values)}</pre>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => render.mutate()} disabled={render.isPending}>Check on the server</Button>
          {render.data && <Button onClick={() => askInChat(render.data)}><MessagesSquare aria-hidden="true" className="h-4 w-4" /> Ask in chat</Button>}
        </div>
        {render.isError && <p role="alert" className="text-xs text-bad">{render.error.message}</p>}
        {render.data && <p className="text-xs text-ok">Ready: the server rendered the prompt.</p>}
      </Card>

      <Card>
        <CardTitle className="text-sm">History</CardTitle>
        <ol className="mt-2 space-y-1 text-xs" aria-label="Versions">
          {p.versions.map((v) => (
            <li key={v.version}><span className="font-medium text-fg">v{v.version}</span> · {v.note ?? "no note"} · by {v.created_by} · {new Date(v.created_at).toLocaleString()}</li>
          ))}
        </ol>
      </Card>
    </>
  );
}
