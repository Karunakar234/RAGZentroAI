import type { Metadata } from "next";

import { EmbeddingsPage } from "@/components/embeddings-page";

export const metadata: Metadata = { title: "Embeddings" };

export default function Page() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Embeddings</h1>
        <p className="mt-1 text-sm text-muted">Embedding models from your providers and the knowledge bases that use them.</p>
      </header>
      <EmbeddingsPage />
    </div>
  );
}
