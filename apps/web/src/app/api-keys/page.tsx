import type { Metadata } from "next";

import { ApiKeys } from "@/components/api-keys";

export const metadata: Metadata = { title: "API Keys" };

export default function Page() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">API Keys</h1>
        <p className="mt-1 text-sm text-muted">Keys for scripts and other apps to call the API as this organization.</p>
      </header>
      <ApiKeys />
    </div>
  );
}
