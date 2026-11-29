import type { Metadata } from "next";
import { Suspense } from "react";

import { ChatWorkspace } from "@/components/chat-workspace";

export const metadata: Metadata = { title: "AI Chat" };

export default function ChatPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">AI Chat</h1>
        <p className="mt-1 text-sm text-muted">Ask questions about a knowledge base. Every answer cites the passages it is based on.</p>
      </header>
      {/* reads ?kb= from the URL, which is request-time data under Cache Components */}
      <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
        <ChatWorkspace />
      </Suspense>
    </div>
  );
}
