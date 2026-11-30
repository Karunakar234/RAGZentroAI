import type { Metadata } from "next";

import { DeveloperPortal } from "@/components/developer-portal";

export const metadata: Metadata = { title: "Developer Portal" };

export default function Page() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Developer Portal</h1>
        <p className="mt-1 text-sm text-muted">The API reference, generated from the gateway, with SDK and curl examples.</p>
      </header>
      <DeveloperPortal />
    </div>
  );
}
