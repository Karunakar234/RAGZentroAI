import type { Metadata } from "next";

import { KnowledgeBases } from "@/components/knowledge-bases";

export const metadata: Metadata = { title: "Document Explorer" };

export default function DocumentsPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Document Explorer</h1>
        <p className="mt-1 text-sm text-muted">Pick a knowledge base to upload documents, follow indexing and inspect chunks.</p>
      </header>
      <KnowledgeBases compact />
    </div>
  );
}
