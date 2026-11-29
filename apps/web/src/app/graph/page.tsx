import type { Metadata } from "next";
import { Suspense } from "react";

import { GraphExplorer } from "@/components/graph-explorer";

export const metadata: Metadata = { title: "Graph Explorer" };

export default function GraphPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Graph Explorer</h1>
        <p className="mt-1 text-sm text-muted">Entities and relations extracted from your documents, each linked to the passages that state it.</p>
      </header>
      {/* reads ?kb= from the URL, which is request-time data under Cache Components */}
      <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
        <GraphExplorer />
      </Suspense>
    </div>
  );
}
