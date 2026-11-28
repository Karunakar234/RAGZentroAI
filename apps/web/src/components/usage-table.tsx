"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { formatTokens, formatUsd, readProblem, type UsageSummary } from "@/lib/models";
import { cn } from "@/lib/utils";

async function fetchUsage(days: number): Promise<UsageSummary> {
  const res = await fetch(`/api/usage?days=${days}`, { cache: "no-store" });
  if (!res.ok) throw new Error(await readProblem(res));
  return (await res.json()) as UsageSummary;
}

export function UsageTable() {
  const [days, setDays] = useState(30);
  const usage = useQuery({ queryKey: ["usage", days], queryFn: () => fetchUsage(days) });
  const t = usage.data?.totals;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Period">
        {[1, 7, 30, 90].map((d) => (
          <button key={d} type="button" onClick={() => setDays(d)} aria-pressed={days === d}
            className={cn("rounded-full border px-3 py-1 text-xs", days === d ? "border-accent/40 bg-accent/15 text-fg" : "border-glass-border text-muted")}>
            {d === 1 ? "24 hours" : `${d} days`}
          </button>
        ))}
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <Card>
          <CardDescription className="mt-0">Requests</CardDescription>
          <p className="mt-1 text-2xl font-semibold">{t ? formatTokens(t.requests) : "–"}</p>
        </Card>
        <Card>
          <CardDescription className="mt-0">Tokens (in / out)</CardDescription>
          <p className="mt-1 text-2xl font-semibold">{t ? `${formatTokens(t.prompt_tokens)} / ${formatTokens(t.completion_tokens)}` : "–"}</p>
          {t?.tokens_estimated && <p className="text-xs text-warn">includes estimated counts</p>}
        </Card>
        <Card>
          <CardDescription className="mt-0">Cost</CardDescription>
          <p className="mt-1 text-2xl font-semibold">{t ? formatUsd(t.cost_usd) : "–"}</p>
          {t?.cost_incomplete && <p className="text-xs text-warn">some models have no price configured</p>}
        </Card>
      </div>

      <Card>
        <CardTitle>By model</CardTitle>
        <CardDescription>
          Token counts are <em>measured</em> when the provider reports them and <em>estimated</em> (≈4 characters per token)
          otherwise. Costs use the prices you configured; local models cost $0.
        </CardDescription>
        {usage.isError && <p role="alert" className="mt-4 text-sm text-bad">{usage.error.message}</p>}
        {/* keyboard users must be able to scroll the table on narrow screens */}
        <div className="mt-4 overflow-x-auto" tabIndex={0} role="region" aria-label="Usage by model table">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th scope="col" className="py-2 pr-4 font-medium">Model</th>
                <th scope="col" className="py-2 pr-4 font-medium">Type</th>
                <th scope="col" className="py-2 pr-4 text-right font-medium">Requests</th>
                <th scope="col" className="py-2 pr-4 text-right font-medium">Errors</th>
                <th scope="col" className="py-2 pr-4 text-right font-medium">Tokens in / out</th>
                <th scope="col" className="py-2 pr-4 text-right font-medium">Avg latency</th>
                <th scope="col" className="py-2 text-right font-medium">Cost</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-glass-border">
              {usage.data?.data.length === 0 && (
                <tr><td colSpan={7} className="py-6 text-center text-muted">No usage in this period. Try the Playground.</td></tr>
              )}
              {usage.data?.data.map((r) => (
                <tr key={`${r.model}-${r.operation}`}>
                  <td className="py-2 pr-4 font-medium">{r.model}</td>
                  <td className="py-2 pr-4 text-muted">{r.operation}</td>
                  <td className="py-2 pr-4 text-right">{formatTokens(r.requests)}</td>
                  <td className="py-2 pr-4 text-right">{r.errors ? <Badge tone="bad">{r.errors}</Badge> : 0}</td>
                  <td className="py-2 pr-4 text-right">
                    {formatTokens(r.prompt_tokens)} / {formatTokens(r.completion_tokens)}
                    {r.tokens_estimated && <Badge tone="warn" className="ml-1">est.</Badge>}
                  </td>
                  <td className="py-2 pr-4 text-right">{r.avg_latency_ms !== null ? `${(r.avg_latency_ms / 1000).toFixed(1)} s` : "–"}</td>
                  <td className="py-2 text-right">{r.cost_incomplete && r.cost_usd === null ? "no price" : formatUsd(r.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
