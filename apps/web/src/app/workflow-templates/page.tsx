import type { Metadata } from "next";

import { WorkflowTemplates } from "@/components/workflows";

export const metadata: Metadata = { title: "Workflow Templates" };

export default function Page() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Workflow Templates</h1>
        <p className="mt-1 text-sm text-muted">Working workflows to start from: pick a knowledge base and a model, then edit and publish.</p>
      </header>
      <WorkflowTemplates />
    </div>
  );
}
