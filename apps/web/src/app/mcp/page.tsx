import type { Metadata } from "next";

import { McpTools } from "@/components/mcp-tools";

export const metadata: Metadata = { title: "MCP Tools" };

export default function McpPage() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">MCP Tools</h1>
        <p className="mt-1 text-sm text-muted">
          Tools from Model Context Protocol servers, offered to the research agent. Every tool asks for your approval
          before it runs until you mark it read-only.
        </p>
      </header>
      <McpTools />
    </div>
  );
}
