"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Pencil, Search, Trash2 } from "lucide-react";
import { useDeferredValue, useState } from "react";

import { fieldClass } from "@/components/knowledge-bases";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { getJson, send } from "@/lib/knowledge";
import { describeSettings, groupByKind, KIND_LABEL, type Memory, type MemorySettings, SOURCE_LABEL, usage } from "@/lib/memory";
import { cn } from "@/lib/utils";

const KEY = ["memories"];

export function MemoryPage() {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const [error, setError] = useState<string | null>(null);
  const list = useQuery({
    queryKey: [...KEY, q],
    queryFn: () => getJson<{ data: Memory[]; settings: MemorySettings }>(`/api/memories${q ? `?q=${encodeURIComponent(q)}` : ""}`),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: KEY });
  const onError = (e: Error) => setError(e.message);
  const settings = useMutation({
    mutationFn: (body: Partial<MemorySettings>) => send("/api/memory-settings", "PUT", body),
    onSuccess: refresh, onError,
  });
  const wipe = useMutation({ mutationFn: () => send("/api/memories", "DELETE"), onSuccess: refresh, onError });
  const s = list.data?.settings;
  return (
    <div className="space-y-6">
      {list.isError && <p role="alert" className="text-sm text-bad">{list.error.message}</p>}
      {error && <p role="alert" className="text-sm text-bad">{error}</p>}
      {s && (
        <Card className="space-y-3">
          <CardTitle>Settings</CardTitle>
          <p className="text-sm text-muted" role="status">{describeSettings(s)}</p>
          <div className="flex flex-wrap items-center gap-4 text-sm">
            <label className="flex items-center gap-2"><input type="checkbox" checked={!s.paused} disabled={settings.isPending}
              onChange={() => settings.mutate({ paused: !s.paused })} /> Remember new facts</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={s.recall} disabled={settings.isPending}
              onChange={() => settings.mutate({ recall: !s.recall })} /> Use memories in answers</label>
            <a className="ml-auto inline-flex items-center gap-1 text-accent underline" href="/api/memories/export" download="memories.json">
              <Download aria-hidden="true" className="h-4 w-4" /> Export (JSON)</a>
            <Button variant="outline" size="sm" disabled={wipe.isPending || !list.data?.data.length}
              onClick={() => { if (window.confirm("Delete ALL your memories? This cannot be undone.")) wipe.mutate(); }}>
              <Trash2 aria-hidden="true" className="h-3.5 w-3.5" /> Delete all
            </Button>
          </div>
          <CardDescription>
            Only what you say about yourself in chat is remembered (never what documents, web pages or tools say), and
            nothing that looks like a password, key, card or ID number. Deleting is permanent.
          </CardDescription>
        </Card>
      )}
      <label className="flex max-w-md items-center gap-2 text-xs text-muted">
        <Search aria-hidden="true" className="h-3.5 w-3.5" />
        <input className={fieldClass} aria-label="Search memories" placeholder="Search memories" value={search} maxLength={200}
          onChange={(e) => setSearch(e.target.value)} />
      </label>
      {list.data?.data.length === 0 && <p className="text-sm text-muted" role="status">{q ? "No memory matches." : "Nothing remembered yet."}</p>}
      {groupByKind(list.data?.data ?? []).map(([kind, items]) => (
        <section key={kind} aria-label={KIND_LABEL[kind]} className="space-y-2">
          <h2 className="text-sm font-semibold">{KIND_LABEL[kind]}</h2>
          <ul className="space-y-2">{items.map((m) => <MemoryRow key={m.id} memory={m} onChange={refresh} onError={onError} />)}</ul>
        </section>
      ))}
    </div>
  );
}

function MemoryRow({ memory, onChange, onError }: { memory: Memory; onChange: () => void; onError: (e: Error) => void }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(memory.content);
  const save = useMutation({
    mutationFn: () => send(`/api/memories/${memory.id}`, "PATCH", { content: text.trim() }),
    onSuccess: () => { setEditing(false); onChange(); }, onError,
  });
  const remove = useMutation({ mutationFn: () => send(`/api/memories/${memory.id}`, "DELETE"), onSuccess: onChange, onError });
  return (
    <li className="rounded-xl border border-glass-border p-3 text-sm" aria-label={`Memory: ${memory.content}`}>
      {editing ? (
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <input className={cn(fieldClass, "flex-1")} aria-label="Memory text" value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} />
          <Button size="sm" type="submit" disabled={text.trim().length < 3 || save.isPending}>Save</Button>
          <Button size="sm" variant="ghost" onClick={() => { setEditing(false); setText(memory.content); }}>Cancel</Button>
        </form>
      ) : (
        <div className="flex items-start gap-2">
          <p className="min-w-0 flex-1">{memory.content}</p>
          {memory.kind === "fact" && <Badge tone="neutral">{memory.category}</Badge>}
          <Button size="sm" variant="ghost" aria-label={`Edit: ${memory.content}`} onClick={() => setEditing(true)}><Pencil aria-hidden="true" className="h-3.5 w-3.5" /></Button>
          <Button size="sm" variant="ghost" aria-label={`Delete: ${memory.content}`} disabled={remove.isPending}
            onClick={() => remove.mutate()}><Trash2 aria-hidden="true" className="h-3.5 w-3.5" /></Button>
        </div>
      )}
      <p className="mt-1 text-[11px] text-muted">{SOURCE_LABEL[memory.source_kind]} · {usage(memory)} · {new Date(memory.updated_at).toLocaleDateString()}</p>
    </li>
  );
}
