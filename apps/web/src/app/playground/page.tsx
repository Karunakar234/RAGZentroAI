import type { Metadata } from "next";

import { Playground } from "@/components/playground";

export const metadata: Metadata = { title: "Playground" };

export default function PlaygroundPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Playground</h1>
        <p className="mt-1 text-sm text-muted">Chat with any connected model. Responses stream token by token; usage and cost appear when each reply finishes.</p>
      </header>
      <Playground />
    </div>
  );
}
