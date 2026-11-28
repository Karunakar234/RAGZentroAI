import type { Metadata } from "next";

import { KnowledgeBases } from "@/components/knowledge-bases";

export const metadata: Metadata = { title: "Knowledge Bases" };

export default function KnowledgePage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Knowledge Bases</h1>
        <p className="mt-1 text-sm text-muted">Collections of documents that are extracted, chunked and embedded for retrieval.</p>
      </header>
      <KnowledgeBases />
    </div>
  );
}
