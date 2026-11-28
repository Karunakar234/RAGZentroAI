import type { Metadata } from "next";
import { Suspense } from "react";

import { DocumentExplorer } from "@/components/document-explorer";

export const metadata: Metadata = { title: "Document Explorer" };

/** The id is runtime data (no generateStaticParams), so it is read inside a Suspense boundary. */
export default function KnowledgeBasePage({ params }: PageProps<"/knowledge/[id]">) {
  return (
    <Suspense fallback={<p className="text-sm text-muted">Loading knowledge base…</p>}>
      <DocumentExplorer params={params} />
    </Suspense>
  );
}
