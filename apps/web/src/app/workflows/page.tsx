import type { Metadata } from "next";

import { WorkflowList } from "@/components/workflows";

export const metadata: Metadata = { title: "Workflow Builder" };

export default function Page() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Workflow Builder</h1>
        <p className="mt-1 text-sm text-muted">Chain retrieval, answers, agents, SQL, tools, conditions and approvals into versioned workflows that run in the background, on a schedule or from a webhook.</p>
      </header>
      <WorkflowList />
    </div>
  );
}
