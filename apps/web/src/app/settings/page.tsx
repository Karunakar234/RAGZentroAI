import type { Metadata } from "next";

import { SettingsPage } from "@/components/settings-page";

export const metadata: Metadata = { title: "Settings" };

export default function Page() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
        <p className="mt-1 text-sm text-muted">Preferences for this browser, memory, access and system status.</p>
      </header>
      <SettingsPage />
    </div>
  );
}
