import type { Metadata } from "next";

import { ProvidersPanel } from "@/components/providers-panel";

export const metadata: Metadata = { title: "Models & Providers" };

export default function ProvidersPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Models &amp; Providers</h1>
        <p className="mt-1 text-sm text-muted">The built-in Ollama provider runs models on your own machine. Add cloud or self-hosted providers with your own API keys.</p>
      </header>
      <ProvidersPanel />
    </div>
  );
}
