import type { Metadata } from "next";

import { ExecutionHistory } from "@/components/multi-agent";

export const metadata: Metadata = { title: "Execution History" };

export default function ExecutionsPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Execution History</h1>
        <p className="mt-1 text-sm text-muted">Every multi-agent run as a tree: the plan, each agent’s steps and handoffs, and which agent produced each citation.</p>
      </header>
      <ExecutionHistory />
    </div>
  );
}
