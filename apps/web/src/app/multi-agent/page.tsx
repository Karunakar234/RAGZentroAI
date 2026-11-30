import type { Metadata } from "next";
import { Suspense } from "react";

import { MultiAgentWorkspace } from "@/components/multi-agent";

export const metadata: Metadata = { title: "Multi-Agent Workspace" };

export default function MultiAgentPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Multi-Agent Workspace</h1>
        <p className="mt-1 text-sm text-muted">A supervisor plans your task for specialist agents under shared budgets; you can review the plan and approve every side effect.</p>
      </header>
      {/* reads ?kb= and ?run= from the URL, which is request-time data under Cache Components */}
      <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
        <MultiAgentWorkspace />
      </Suspense>
    </div>
  );
}
