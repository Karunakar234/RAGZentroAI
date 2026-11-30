"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, KeyRound, Plus } from "lucide-react";
import Link from "next/link";
import { type FormEvent, useState } from "react";

import { fieldClass } from "@/components/knowledge-bases";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { getJson, send } from "@/lib/knowledge";
import { cn } from "@/lib/utils";
import { type ApiKeyRow, type CreatedKey, relativeTime } from "@/lib/workspace";

const EXPIRY = [{ days: 30, label: "30 days" }, { days: 90, label: "90 days" }, { days: 365, label: "1 year" }, { days: 0, label: "Never" }];

export function ApiKeys() {
  const qc = useQueryClient();
  const keys = useQuery({ queryKey: ["api-keys"], queryFn: () => getJson<{ data: ApiKeyRow[] }>("/api/api-keys").then((r) => r.data) });
  const [name, setName] = useState("");
  const [days, setDays] = useState(90);
  const [created, setCreated] = useState<CreatedKey | null>(null);
  const [copied, setCopied] = useState(false);

  const create = useMutation({
    mutationFn: async () => (await (await send("/api/api-keys", "POST", { name: name.trim(), ...(days ? { expires_in_days: days } : {}) })).json()) as CreatedKey,
    onSuccess: async (k) => {
      setCreated(k);
      setCopied(false);
      setName("");
      await qc.invalidateQueries({ queryKey: ["api-keys"] });
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => send(`/api/api-keys/${id}`, "DELETE"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["api-keys"] }),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (name.trim()) create.mutate();
  }

  async function copy() {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created.key);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className="space-y-4">
      <Card className="space-y-3">
        <CardTitle className="text-base">Create a key</CardTitle>
        <CardDescription>
          Keys let scripts and other apps call the API as this organization (<Link className="text-accent underline" href="/developers">Developer Portal</Link>).
          The key is shown once. Only a fingerprint is stored, so it cannot be shown again.
        </CardDescription>
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2" aria-label="Create an API key">
          <label className="block min-w-0 flex-1 text-xs font-medium text-muted">Name
            <input className={cn(fieldClass, "mt-1")} maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. ApplyZentro backend" />
          </label>
          <label className="block text-xs font-medium text-muted">Expires
            <select className={cn(fieldClass, "mt-1")} value={days} onChange={(e) => setDays(Number(e.target.value))}>
              {EXPIRY.map((x) => <option key={x.days} value={x.days}>{x.label}</option>)}
            </select>
          </label>
          <Button type="submit" disabled={!name.trim() || create.isPending}><Plus aria-hidden="true" className="h-4 w-4" /> Create key</Button>
        </form>
        {create.isError && <p role="alert" className="text-xs text-bad">{create.error.message}</p>}
      </Card>

      {created && (
        <Card className="space-y-2 border-ok/40" role="region" aria-label="New API key">
          <div className="flex items-center gap-2">
            <KeyRound aria-hidden="true" className="h-4 w-4 text-ok" />
            <CardTitle className="text-base">Copy “{created.name}” now</CardTitle>
          </div>
          <CardDescription>This is the only time the key is shown. Store it in a secret manager.</CardDescription>
          <div className="flex items-center gap-2">
            <code className="min-w-0 flex-1 break-all rounded-lg bg-glass-strong p-2 text-xs" aria-label="API key">{created.key}</code>
            <Button variant="outline" onClick={() => void copy()}>{copied ? <Check aria-hidden="true" className="h-4 w-4" /> : <Copy aria-hidden="true" className="h-4 w-4" />} {copied ? "Copied" : "Copy"}</Button>
          </div>
          <Button variant="ghost" size="sm" onClick={() => setCreated(null)}>I have stored it</Button>
        </Card>
      )}

      <Card>
        <CardTitle className="text-sm">Keys</CardTitle>
        {keys.isError && <p role="alert" className="mt-2 text-xs text-bad">{keys.error.message}</p>}
        {keys.data?.length === 0 && <p className="mt-2 text-xs text-muted">No keys yet.</p>}
        {(keys.data?.length ?? 0) > 0 && (
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-muted">
                <tr><th className="py-1 pr-3 font-medium">Name</th><th className="pr-3 font-medium">Key</th><th className="pr-3 font-medium">Status</th>
                  <th className="pr-3 font-medium">Last used</th><th className="pr-3 font-medium">Expires</th><th className="sr-only">Actions</th></tr>
              </thead>
              <tbody>
                {keys.data!.map((k) => (
                  <tr key={k.id} className="border-t border-glass-border">
                    <td className="py-2 pr-3">{k.name}<span className="block text-xs text-muted">by {k.created_by}</span></td>
                    <td className="pr-3 font-mono text-xs">rgz_…{k.hint.replace("…", "")}</td>
                    <td className="pr-3"><Badge tone={k.status === "active" ? "ok" : "neutral"}>{k.status}</Badge></td>
                    <td className="pr-3 text-xs">{relativeTime(k.last_used_at)}</td>
                    <td className="pr-3 text-xs">{k.expires_at ? relativeTime(k.expires_at) : "never"}</td>
                    <td className="text-right">
                      {k.status === "active" && (
                        <Button variant="outline" size="sm" disabled={revoke.isPending} aria-label={`Revoke ${k.name}`}
                          onClick={() => { if (window.confirm(`Revoke “${k.name}”? Requests using it will fail.`)) revoke.mutate(k.id); }}>Revoke</Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {revoke.isError && <p role="alert" className="mt-2 text-xs text-bad">{revoke.error.message}</p>}
      </Card>
    </div>
  );
}
