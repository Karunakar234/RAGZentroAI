"use client";

import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";

import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import type { PlatformHealth } from "@/lib/health";

const COMPONENT_LABEL: Record<string, string> = {
  "api-gateway": "API Gateway (Spring Boot)",
  "ai-engine": "AI Engine (FastAPI)",
  database: "PostgreSQL + pgvector",
};

export async function fetchHealth(): Promise<PlatformHealth> {
  // The BFF answers 503 with a valid body when something is down, so don't treat that as an error.
  const res = await fetch("/api/health", { cache: "no-store" });
  return (await res.json()) as PlatformHealth;
}

export function SystemStatus() {
  const { data, isPending, isFetching, refetch } = useQuery({
    queryKey: ["platform-health"],
    queryFn: fetchHealth,
    refetchInterval: 15_000,
  });

  return (
    <Card aria-busy={isPending}>
      <div className="flex items-start justify-between gap-4">
        <div>
          <CardTitle>System status</CardTitle>
          <CardDescription>Live health of every RAGZentro AI service. Refreshes every 15 seconds.</CardDescription>
        </div>
        <div className="flex items-center gap-2">
          {data && <StatusBadge status={data.status} />}
          <Button variant="outline" size="icon" onClick={() => refetch()} aria-label="Refresh status" disabled={isFetching}>
            <RefreshCw aria-hidden="true" className={isFetching ? "h-4 w-4 animate-spin" : "h-4 w-4"} />
          </Button>
        </div>
      </div>

      {isPending ? (
        <p className="mt-4 text-sm text-muted">Checking services…</p>
      ) : (
        <ul className="mt-4 divide-y divide-glass-border">
          {data?.components.map((c) => (
            <li key={c.name} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-3">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">{COMPONENT_LABEL[c.name] ?? c.name}</p>
                <p className="text-xs text-muted">
                  {c.required ? "Required" : "Optional"}
                  {c.latencyMs !== null && ` · ${c.latencyMs} ms`}
                  {Object.entries(c.details).map(([k, v]) => ` · ${k}: ${String(v)}`).join("")}
                </p>
              </div>
              <StatusBadge status={c.status} />
            </li>
          ))}
        </ul>
      )}
      {data && <p className="mt-3 text-xs text-muted">Last checked {new Date(data.checkedAt).toLocaleTimeString()}</p>}
    </Card>
  );
}
