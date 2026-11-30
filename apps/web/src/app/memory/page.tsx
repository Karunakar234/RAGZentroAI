import type { Metadata } from "next";

import { MemoryPage } from "@/components/memory-page";

export const metadata: Metadata = { title: "Memory" };

export default function Memory() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Memory</h1>
        <p className="mt-1 text-sm text-muted">What the assistant remembers about you across conversations. You can edit, delete, export or pause it.</p>
      </header>
      <MemoryPage />
    </div>
  );
}
