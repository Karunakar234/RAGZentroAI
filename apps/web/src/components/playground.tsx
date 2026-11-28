"use client";

import { useQuery } from "@tanstack/react-query";
import { Eraser, Send, Square } from "lucide-react";
import { type FormEvent, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { type Attempt, type Cost, describeError, formatTokens, formatUsd, type ModelsResponse, readProblem, type UsageTotals } from "@/lib/models";
import { parseSse } from "@/lib/sse";
import { cn } from "@/lib/utils";

interface Turn {
  role: "user" | "assistant";
  content: string;
  /** assistant-only metadata */
  model?: string;
  attempts?: Attempt[];
  usage?: UsageTotals;
  cost?: Cost;
  latencyMs?: number;
  error?: string;
  partial?: boolean;
}

const fieldClass =
  "w-full rounded-xl border border-glass-border bg-glass px-3 py-2 text-sm text-fg placeholder:text-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50";

export async function fetchModels(): Promise<ModelsResponse> {
  const res = await fetch("/api/models", { cache: "no-store" });
  if (!res.ok) throw new Error(await readProblem(res));
  return (await res.json()) as ModelsResponse;
}

export function Playground() {
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  const chatModels = (models.data?.data ?? []).filter((m) => m.capabilities.chat);

  const [model, setModel] = useState("");
  const [fallback, setFallback] = useState("");
  const [system, setSystem] = useState("You are a helpful, concise assistant.");
  const [input, setInput] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const selected = model || chatModels[0]?.id || "";

  function patchLast(patch: Partial<Turn> | ((t: Turn) => Partial<Turn>)) {
    setTurns((prev) => {
      const next = [...prev];
      const last = next[next.length - 1];
      if (last) next[next.length - 1] = { ...last, ...(typeof patch === "function" ? patch(last) : patch) };
      return next;
    });
  }

  async function send(e: FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text || !selected || busy) return;
    const history = [...turns.filter((t) => !t.error), { role: "user" as const, content: text }];
    setTurns([...turns, { role: "user", content: text }, { role: "assistant", content: "" }]);
    setInput("");
    setBusy(true);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          model: selected,
          stream: true,
          fallback_models: fallback && fallback !== selected ? [fallback] : [],
          messages: [
            ...(system.trim() ? [{ role: "system", content: system.trim() }] : []),
            ...history.map((t) => ({ role: t.role, content: t.content })),
          ],
        }),
      });
      if (!res.ok || !res.body) {
        patchLast({ error: await readProblem(res) });
        return;
      }
      for await (const ev of parseSse(res.body)) {
        const data = JSON.parse(ev.data) as Record<string, unknown>;
        if (ev.event === "start") patchLast({ model: data.model as string, attempts: data.attempts as Attempt[] });
        else if (ev.event === "delta") patchLast((t) => ({ content: t.content + (data.content as string) }));
        else if (ev.event === "done")
          patchLast({ usage: data.usage as UsageTotals, cost: data.cost as Cost, latencyMs: data.latency_ms as number });
        else if (ev.event === "error")
          patchLast({ error: describeError(data.code as string), partial: Boolean(data.partial),
            attempts: (data.attempts as Attempt[] | undefined) ?? undefined });
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") patchLast({ error: "Stopped", partial: true });
      else patchLast({ error: "Connection lost while streaming." });
    } finally {
      setBusy(false);
      abortRef.current = null;
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[18rem_1fr]">
      <Card className="h-fit space-y-4">
        <div>
          <CardTitle>Model</CardTitle>
          <CardDescription>Local models run on your machine; cloud models use your own API keys.</CardDescription>
        </div>
        <label className="block text-xs font-medium text-muted">
          Primary model
          <select aria-label="Primary model" className={cn(fieldClass, "mt-1")} value={selected}
            onChange={(e) => setModel(e.target.value)} disabled={!chatModels.length}>
            {chatModels.map((m) => (
              <option key={m.id} value={m.id}>{m.id}{m.local ? " (local)" : ""}</option>
            ))}
          </select>
        </label>
        <label className="block text-xs font-medium text-muted">
          Fallback model (used only if the primary fails before answering)
          <select aria-label="Fallback model" className={cn(fieldClass, "mt-1")} value={fallback}
            onChange={(e) => setFallback(e.target.value)}>
            <option value="">None</option>
            {chatModels.filter((m) => m.id !== selected).map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
          </select>
        </label>
        <label className="block text-xs font-medium text-muted">
          System prompt
          <textarea aria-label="System prompt" className={cn(fieldClass, "mt-1 h-28 resize-y")} value={system}
            onChange={(e) => setSystem(e.target.value)} />
        </label>
        {models.isPending && <p className="text-xs text-muted">Loading models…</p>}
        {models.isError && <p role="alert" className="text-xs text-bad">Could not load models: {models.error.message}</p>}
        {models.data && !chatModels.length && (
          <p className="text-xs text-warn">
            No chat models found. Install Ollama and run <code>ollama pull qwen3:8b</code>, or add a provider.
          </p>
        )}
        {models.data?.providers.filter((p) => p.status === "down").map((p) => (
          <p key={p.name} className="text-xs text-muted">⚠ {p.name}: {describeError(p.error ?? "provider_error")}</p>
        ))}
      </Card>

      <Card className="flex min-h-[32rem] flex-col">
        <div className="flex items-center justify-between gap-2">
          <CardTitle>Chat</CardTitle>
          <Button variant="ghost" size="sm" onClick={() => setTurns([])} disabled={busy || !turns.length}>
            <Eraser aria-hidden="true" className="h-4 w-4" /> Clear
          </Button>
        </div>

        <ol aria-label="Conversation" aria-live="polite" className="mt-4 flex-1 space-y-4 overflow-y-auto">
          {!turns.length && <li className="text-sm text-muted">Ask anything to try the selected model.</li>}
          {turns.map((t, i) => (
            <li key={i} className={t.role === "user" ? "ml-8" : "mr-8"}>
              <div className={cn("rounded-2xl px-4 py-3 text-sm whitespace-pre-wrap break-words",
                t.role === "user" ? "bg-accent/15" : "bg-glass-strong")}>
                {t.content || (t.role === "assistant" && !t.error ? <span className="text-muted">…</span> : null)}
              </div>
              {t.role === "assistant" && (
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-muted">
                  {t.model && <Badge>{t.model}</Badge>}
                  {t.attempts && t.attempts.length > 0 && (
                    <Badge tone="warn" title={t.attempts.map((a) => `${a.model}: ${describeError(a.error)}`).join("\n")}>
                      fallback after {t.attempts.length} failure{t.attempts.length > 1 ? "s" : ""}
                    </Badge>
                  )}
                  {t.usage && (
                    <span>
                      {formatTokens(t.usage.prompt_tokens)} in · {formatTokens(t.usage.completion_tokens)} out
                      {t.usage.estimated ? " (estimated)" : " (measured)"}
                    </span>
                  )}
                  {t.cost && <span>· {formatUsd(t.cost.usd)}{t.cost.estimated ? " est." : ""}</span>}
                  {t.latencyMs !== undefined && <span>· {(t.latencyMs / 1000).toFixed(1)} s</span>}
                  {t.error && <Badge tone="bad" role="alert">{t.partial ? `Interrupted: ${t.error}` : t.error}</Badge>}
                </div>
              )}
            </li>
          ))}
        </ol>

        <form onSubmit={send} className="mt-4 flex gap-2">
          <label htmlFor="prompt" className="sr-only">Message</label>
          <textarea id="prompt" className={cn(fieldClass, "h-12 flex-1 resize-none")} value={input}
            placeholder={selected ? `Message ${selected}` : "Choose a model first"}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                e.currentTarget.form?.requestSubmit();
              }
            }} />
          {busy ? (
            <Button variant="outline" onClick={() => abortRef.current?.abort()} aria-label="Stop generating">
              <Square aria-hidden="true" className="h-4 w-4" /> Stop
            </Button>
          ) : (
            <Button type="submit" disabled={!input.trim() || !selected} aria-label="Send message">
              <Send aria-hidden="true" className="h-4 w-4" /> Send
            </Button>
          )}
        </form>
      </Card>
    </div>
  );
}
