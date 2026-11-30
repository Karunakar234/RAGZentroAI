import type { Metadata } from "next";

import { RagStudio } from "@/components/rag-studio";

export const metadata: Metadata = { title: "RAG Strategy Studio" };

export default function Page() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">RAG Strategy Studio</h1>
        <p className="mt-1 text-sm text-muted">Run one query through several retrieval strategies and compare what each finds.</p>
      </header>
      <RagStudio />
    </div>
  );
}
