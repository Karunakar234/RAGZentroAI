import type { Metadata } from "next";
import { Suspense } from "react";

import { PromptLibrary } from "@/components/prompt-library";

export const metadata: Metadata = { title: "Prompt Library" };

export default function Page() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Prompt Library</h1>
        <p className="mt-1 text-sm text-muted">Versioned prompt templates with variables, usable in chat, agents and the API.</p>
      </header>
      <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
        <PromptLibrary />
      </Suspense>
    </div>
  );
}
