import type { Metadata } from "next";
import { Suspense } from "react";

import { Connectors } from "@/components/connectors";

export const metadata: Metadata = { title: "Connectors" };

export default function ConnectorsPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Connectors</h1>
        <p className="mt-1 text-sm text-muted">Keep a knowledge base in sync with web pages, a GitHub repository or a shared folder.</p>
      </header>
      {/* reads ?kb= from the URL, which is request-time data under Cache Components */}
      <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
        <Connectors />
      </Suspense>
    </div>
  );
}
