import type { Metadata } from "next";
import { Suspense } from "react";

import { AgentRuns } from "@/components/agent-runs";

export const metadata: Metadata = { title: "Agent Runs" };

export default function AgentsPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Agent Runs</h1>
        <p className="mt-1 text-sm text-muted">A research agent that searches and reads your documents step by step, within hard budgets, with every step saved.</p>
      </header>
      {/* reads ?kb= from the URL, which is request-time data under Cache Components */}
      <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
        <AgentRuns />
      </Suspense>
    </div>
  );
}
