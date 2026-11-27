import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { StatusBadge } from "./status-badge";
import { SystemStatus } from "./system-status";

function renderWithClient(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("StatusBadge", () => {
  it("conveys status in text, not just color", () => {
    render(<StatusBadge status="degraded" />);
    expect(screen.getByText("Degraded")).toBeInTheDocument();
  });
});

describe("SystemStatus", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("renders each component with its status", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({
      status: "degraded",
      version: "0.1.0",
      checkedAt: "2026-11-27T12:00:00Z",
      components: [
        { name: "api-gateway", status: "up", required: true, latencyMs: null, details: {} },
        { name: "database", status: "up", required: true, latencyMs: 4, details: { pgvector: "0.8.0" } },
        { name: "ai-engine", status: "down", required: false, latencyMs: 9, details: { error: "ConnectException" } },
      ],
    })));

    renderWithClient(<SystemStatus />);

    const db = (await screen.findByText("PostgreSQL + pgvector")).closest("li")!;
    expect(within(db).getByText("Operational")).toBeInTheDocument();
    expect(within(db).getByText(/pgvector: 0.8.0/)).toBeInTheDocument();
    const engine = screen.getByText("AI Engine (FastAPI)").closest("li")!;
    expect(within(engine).getByText("Unavailable")).toBeInTheDocument();
    expect(within(engine).getByText(/Optional/)).toBeInTheDocument();
    expect(screen.getAllByText("Degraded")).toHaveLength(1); // overall badge
  });
});
