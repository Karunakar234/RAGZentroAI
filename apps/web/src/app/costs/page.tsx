import type { Metadata } from "next";

import { UsageTable } from "@/components/usage-table";

export const metadata: Metadata = { title: "Cost & Tokens" };

export default function CostsPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Cost &amp; Tokens</h1>
        <p className="mt-1 text-sm text-muted">Every model request is recorded with its token usage, latency and cost.</p>
      </header>
      <UsageTable />
    </div>
  );
}
