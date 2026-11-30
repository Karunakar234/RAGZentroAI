"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { fieldClass } from "@/components/knowledge-bases";
import { fetchModels } from "@/components/playground";
import { SystemStatus } from "@/components/system-status";
import { ThemeToggle } from "@/components/theme-toggle";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { getJson } from "@/lib/knowledge";
import { getDefaultModel, setDefaultModel } from "@/lib/preferences";
import { cn } from "@/lib/utils";

interface MemorySettings { paused: boolean; recall: boolean }

export function SettingsPage() {
  const models = useQuery({ queryKey: ["models"], queryFn: fetchModels, staleTime: 30_000 });
  const memory = useQuery({ queryKey: ["memory-settings"], queryFn: () => getJson<MemorySettings>("/api/memory-settings") });
  const chatModels = (models.data?.data ?? []).filter((m) => m.capabilities.chat);
  const [model, setModel] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const current = model ?? getDefaultModel();

  return (
    <div className="space-y-4">
      <Card className="space-y-2">
        <CardTitle className="text-base">Appearance</CardTitle>
        <div className="flex items-center gap-3 text-sm">Theme <ThemeToggle /></div>
      </Card>
      <Card className="space-y-2">
        <CardTitle className="text-base">Defaults</CardTitle>
        <CardDescription>Preselected in AI Chat, Agent Runs and the Multi-Agent Workspace on this browser.</CardDescription>
        <label className="block max-w-md text-xs font-medium text-muted">Default chat model
          <select className={cn(fieldClass, "mt-1")} value={current}
            onChange={(e) => { setModel(e.target.value); setDefaultModel(e.target.value); setSaved(true); }}>
            <option value="">First available model</option>
            {chatModels.map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
            {current && !chatModels.some((m) => m.id === current) && <option value={current}>{current} (not reachable now)</option>}
          </select>
        </label>
        {saved && <p role="status" className="text-xs text-ok">Saved on this browser.</p>}
      </Card>
      <Card className="space-y-2">
        <CardTitle className="text-base">Memory</CardTitle>
        <p className="text-sm">
          {memory.isSuccess ? <>Remembering new facts: <strong>{memory.data.paused ? "paused" : "on"}</strong> · Using memories in answers: <strong>{memory.data.recall ? "on" : "off"}</strong></> : memory.isError ? "Memory settings are unavailable." : "Loading…"}
        </p>
        <Link className="text-sm text-accent underline" href="/memory">Manage memories</Link>
      </Card>
      <Card className="space-y-2">
        <CardTitle className="text-base">Access</CardTitle>
        <CardDescription>API keys for scripts and other apps, and the API reference.</CardDescription>
        <div className="flex gap-4 text-sm"><Link className="text-accent underline" href="/api-keys">API Keys</Link><Link className="text-accent underline" href="/developers">Developer Portal</Link></div>
      </Card>
      <section aria-label="System status"><SystemStatus /></section>
    </div>
  );
}
