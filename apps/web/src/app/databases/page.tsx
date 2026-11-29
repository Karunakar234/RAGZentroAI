import type { Metadata } from "next";
import { Suspense } from "react";

import { DatabaseExplorer } from "@/components/database-explorer";

export const metadata: Metadata = { title: "Database Explorer" };

export default function DatabasesPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Database Explorer</h1>
        <p className="mt-1 text-sm text-muted">
          Spreadsheets and read-only database snapshots as tables that chat and agents can query, with an allow-list
          deciding which tables and columns they can see.
        </p>
      </header>
      {/* reads ?kb= from the URL, which is request-time data under Cache Components */}
      <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
        <DatabaseExplorer />
      </Suspense>
    </div>
  );
}
