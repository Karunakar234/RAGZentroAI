"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Pencil, Trash2 } from "lucide-react";
import { type FormEvent, useRef, useState } from "react";

import { fetchModels } from "@/components/playground";
import { StatusBadge } from "@/components/status-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { describeError, type Provider, readProblem } from "@/lib/models";
import { cn } from "@/lib/utils";

/** Common OpenAI-compatible endpoints. Prices are NOT prefilled: they change, so users enter their own. */
export const PRESETS: { label: string; name: string; baseUrl: string }[] = [
  { label: "OpenAI", name: "openai", baseUrl: "https://api.openai.com/v1" },
  { label: "Groq", name: "groq", baseUrl: "https://api.groq.com/openai/v1" },
  { label: "OpenRouter", name: "openrouter", baseUrl: "https://openrouter.ai/api/v1" },
  { label: "DeepSeek", name: "deepseek", baseUrl: "https://api.deepseek.com/v1" },
  { label: "Mistral", name: "mistral", baseUrl: "https://api.mistral.ai/v1" },
  { label: "xAI", name: "xai", baseUrl: "https://api.x.ai/v1" },
  { label: "LM Studio (local)", name: "lmstudio", baseUrl: "http://host.docker.internal:1234/v1" },
];

const fieldClass =
  "w-full rounded-xl border border-glass-border bg-glass px-3 py-2 text-sm text-fg placeholder:text-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50";

async function fetchProviders(): Promise<Provider[]> {
  const res = await fetch("/api/providers", { cache: "no-store" });
  if (!res.ok) throw new Error(await readProblem(res));
  return ((await res.json()) as { data: Provider[] }).data;
}

export function ProvidersPanel() {
  const qc = useQueryClient();
  const providers = useQuery({ queryKey: ["providers"], queryFn: fetchProviders });
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels });
  const [form, setForm] = useState({ name: "", baseUrl: "", apiKey: "", priceModel: "", priceIn: "", priceOut: "" });
  const [formError, setFormError] = useState<string | null>(null);

  const refresh = () => Promise.all([qc.invalidateQueries({ queryKey: ["providers"] }), qc.invalidateQueries({ queryKey: ["models"] })]);

  const create = useMutation({
    mutationFn: async () => {
      const pricing = form.priceModel.trim()
        ? { [form.priceModel.trim()]: { input: Number(form.priceIn || 0), output: Number(form.priceOut || 0) } }
        : {};
      const res = await fetch("/api/providers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: form.name.trim(), kind: "openai_compatible", base_url: form.baseUrl.trim(),
          ...(form.apiKey ? { api_key: form.apiKey } : {}), pricing }),
      });
      if (!res.ok) throw new Error(await readProblem(res));
    },
    onSuccess: async () => {
      setForm({ name: "", baseUrl: "", apiKey: "", priceModel: "", priceIn: "", priceOut: "" });
      setFormError(null);
      await refresh();
    },
    onError: (e: Error) => setFormError(e.message),
  });

  const remove = useMutation({
    mutationFn: async (id: string) => {
      const res = await fetch(`/api/providers/${id}`, { method: "DELETE" });
      if (!res.ok) throw new Error(await readProblem(res));
    },
    onSuccess: refresh,
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    create.mutate();
  }

  const status = new Map((models.data?.providers ?? []).map((p) => [p.name, p]));
  const byProvider = new Map<string, number>();
  for (const m of models.data?.data ?? []) byProvider.set(m.provider, (byProvider.get(m.provider) ?? 0) + 1);

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
      <Card>
        <CardTitle>Configured providers</CardTitle>
        <CardDescription>API keys are encrypted at rest and never shown again; only the last 4 characters are kept as a hint.</CardDescription>
        {providers.isError && <p role="alert" className="mt-4 text-sm text-bad">{providers.error.message}</p>}
        <ul className="mt-4 divide-y divide-glass-border">
          {(providers.data ?? []).map((p) => {
            const s = status.get(p.name);
            return (
              <li key={p.name} className="flex flex-wrap items-center gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-2 text-sm font-medium">
                    {p.name}
                    {p.source === "builtin" && <Badge tone="accent">built-in</Badge>}
                    {p.has_api_key && <Badge><KeyRound aria-hidden="true" className="h-3 w-3" /> key {p.api_key_hint}</Badge>}
                  </p>
                  <p className="truncate text-xs text-muted">{p.base_url}</p>
                  <p className="text-xs text-muted">
                    {s?.status === "up" ? `${byProvider.get(p.name) ?? 0} models` : s ? describeError(s.error ?? "provider_error") : "checking…"}
                  </p>
                </div>
                {s && <StatusBadge status={s.status} />}
                {p.source === "user" && p.id && <ProviderEdit provider={p} onSaved={refresh} />}
                {p.source === "user" && p.id && (
                  <Button variant="ghost" size="icon" aria-label={`Delete provider ${p.name}`} disabled={remove.isPending}
                    onClick={() => { if (window.confirm(`Delete provider "${p.name}" and its stored key?`)) remove.mutate(p.id!); }}>
                    <Trash2 aria-hidden="true" className="h-4 w-4" />
                  </Button>
                )}
              </li>
            );
          })}
        </ul>

        <h3 className="mt-6 text-sm font-semibold">Available models</h3>
        <ul className="mt-2 grid gap-2 sm:grid-cols-2" aria-label="Available models">
          {(models.data?.data ?? []).map((m) => (
            <li key={m.id} className="rounded-xl border border-glass-border px-3 py-2 text-xs">
              <p className="truncate font-medium text-fg">{m.id}</p>
              <p className="mt-1 flex flex-wrap gap-1 text-muted">
                {m.capabilities.chat && <Badge>chat</Badge>}
                {m.capabilities.embeddings && <Badge>embeddings</Badge>}
                {m.capabilities.tools && <Badge>tools</Badge>}
                {m.capabilities.vision && <Badge>vision</Badge>}
                {m.local && <Badge tone="ok">local</Badge>}
                {m.context_length && <span>{Math.round(m.context_length / 1024)}k ctx</span>}
              </p>
            </li>
          ))}
        </ul>
      </Card>

      <Card className="h-fit">
        <CardTitle>Add an OpenAI-compatible provider</CardTitle>
        <CardDescription>OpenAI, Groq, OpenRouter, DeepSeek, Mistral, xAI, LM Studio, vLLM…</CardDescription>
        <form onSubmit={submit} className="mt-4 space-y-3" aria-label="Add provider">
          <label className="block text-xs font-medium text-muted">
            Preset
            <select className={cn(fieldClass, "mt-1")} defaultValue=""
              onChange={(e) => {
                const p = PRESETS.find((x) => x.name === e.target.value);
                if (p) setForm((f) => ({ ...f, name: p.name, baseUrl: p.baseUrl }));
              }}>
              <option value="">Custom</option>
              {PRESETS.map((p) => <option key={p.name} value={p.name}>{p.label}</option>)}
            </select>
          </label>
          <label className="block text-xs font-medium text-muted">
            Name (used as the model prefix)
            <input required pattern="[a-z0-9][a-z0-9\-]{1,39}" className={cn(fieldClass, "mt-1")} value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="groq" />
          </label>
          <label className="block text-xs font-medium text-muted">
            Base URL
            <input required type="url" className={cn(fieldClass, "mt-1")} value={form.baseUrl}
              onChange={(e) => setForm({ ...form, baseUrl: e.target.value })} placeholder="https://api.groq.com/openai/v1" />
          </label>
          <label className="block text-xs font-medium text-muted">
            API key (optional for local servers)
            <input type="password" autoComplete="off" className={cn(fieldClass, "mt-1")} value={form.apiKey}
              onChange={(e) => setForm({ ...form, apiKey: e.target.value })} />
          </label>
          <fieldset className="rounded-xl border border-glass-border p-3">
            <legend className="px-1 text-xs font-medium text-muted">Optional price (USD per 1M tokens) for cost tracking</legend>
            <input aria-label="Priced model name" className={fieldClass} value={form.priceModel} placeholder="model name, e.g. gpt-4.1-mini"
              onChange={(e) => setForm({ ...form, priceModel: e.target.value })} />
            <div className="mt-2 grid grid-cols-2 gap-2">
              <input aria-label="Input price per million tokens" type="number" min="0" step="any" className={fieldClass}
                value={form.priceIn} placeholder="input $" onChange={(e) => setForm({ ...form, priceIn: e.target.value })} />
              <input aria-label="Output price per million tokens" type="number" min="0" step="any" className={fieldClass}
                value={form.priceOut} placeholder="output $" onChange={(e) => setForm({ ...form, priceOut: e.target.value })} />
            </div>
          </fieldset>
          {formError && <p role="alert" className="text-xs text-bad">{formError}</p>}
          <Button type="submit" className="w-full" disabled={create.isPending}>
            {create.isPending ? "Saving…" : "Add provider"}
          </Button>
        </form>
      </Card>
    </div>
  );
}

/** Edit a provider in place (v0.15): base URL, on/off, replace or clear the key. The name cannot change. */
function ProviderEdit({ provider, onSaved }: { provider: { id: string | null; name: string; base_url: string; enabled: boolean; has_api_key: boolean }; onSaved: () => Promise<unknown> | void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [baseUrl, setBaseUrl] = useState(provider.base_url);
  const [enabled, setEnabled] = useState(provider.enabled);
  const [apiKey, setApiKey] = useState("");
  const [clearKey, setClearKey] = useState(false);
  const [open, setOpen] = useState(false);
  const save = useMutation({
    mutationFn: async () => {
      const body: Record<string, unknown> = { enabled };
      if (baseUrl !== provider.base_url) body.base_url = baseUrl;
      if (apiKey) body.api_key = apiKey;
      else if (clearKey) body.clear_api_key = true;
      const res = await fetch(`/api/providers/${provider.id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(await readProblem(res));
    },
    onSuccess: async () => {
      setApiKey("");
      ref.current?.close();
      await onSaved();
    },
  });
  return (
    <>
      <Button variant="ghost" size="icon" aria-label={`Edit provider ${provider.name}`} onClick={() => { setOpen(true); ref.current?.showModal(); }}>
        <Pencil aria-hidden="true" className="h-4 w-4" />
      </Button>
      <dialog ref={ref} aria-label={`Edit provider ${provider.name}`} onClose={() => setOpen(false)} className="glass m-auto w-[min(28rem,calc(100vw-2rem))] rounded-2xl p-4 text-fg backdrop:bg-black/50">
        {open && (
        <form method="dialog" className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <p className="font-medium">Edit {provider.name}</p>
          <label className="block text-xs font-medium text-muted">Base URL
            <input className={cn(fieldClass, "mt-1")} value={baseUrl} maxLength={500} onChange={(e) => setBaseUrl(e.target.value)} />
          </label>
          <label className="block text-xs font-medium text-muted">New API key (leave empty to keep the current one)
            <input type="password" autoComplete="off" className={cn(fieldClass, "mt-1")} value={apiKey} maxLength={1000} onChange={(e) => setApiKey(e.target.value)} />
          </label>
          {provider.has_api_key && (
            <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={clearKey} disabled={Boolean(apiKey)} onChange={(e) => setClearKey(e.target.checked)} /> Remove the stored key</label>
          )}
          <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Enabled</label>
          {save.isError && <p role="alert" className="text-xs text-bad">{save.error.message}</p>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => ref.current?.close()}>Cancel</Button>
            <Button type="submit" disabled={save.isPending}>Save</Button>
          </div>
        </form>
        )}
      </dialog>
    </>
  );
}

