import type { Metadata } from "next";
import { Suspense } from "react";

import { WorkflowEditor } from "@/components/workflow-editor";

export const metadata: Metadata = { title: "Workflow" };

export default function Page({ params }: PageProps<"/workflows/[id]">) {
  return (
    <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
      <WorkflowEditor params={params} />
    </Suspense>
  );
}
