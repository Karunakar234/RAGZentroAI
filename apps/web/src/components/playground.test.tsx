import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Playground } from "./playground";

const MODELS = {
  data: [
    { id: "ollama/qwen3:8b", provider: "ollama", name: "qwen3:8b", local: true, context_length: 40960,
      capabilities: { chat: true, streaming: true, embeddings: false, tools: true, vision: false, thinking: false } },
    { id: "ollama/nomic-embed-text", provider: "ollama", name: "nomic-embed-text", local: true, context_length: null,
      capabilities: { chat: false, streaming: false, embeddings: true, tools: null, vision: null, thinking: null } },
    { id: "groq/llama", provider: "groq", name: "llama", local: false, context_length: null,
      capabilities: { chat: true, streaming: true, embeddings: false, tools: null, vision: null, thinking: null } },
  ],
  providers: [{ name: "ollama", status: "up", error: null, model_count: 2 }, { name: "groq", status: "up", error: null, model_count: 1 }],
};

function sseResponse(events: [string, unknown][]): Response {
  const body = events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
  return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
}

function setup(chat: (body: Record<string, unknown>) => Response) {
  const calls: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/models") return Response.json(MODELS);
    const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    calls.push(body);
    return chat(body);
  }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><Playground /></QueryClientProvider>);
  return calls;
}

async function sendMessage(text: string) {
  await screen.findByRole("option", { name: "ollama/qwen3:8b (local)" });
  fireEvent.change(screen.getByLabelText("Message"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Send message" }));
}

describe("Playground", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("lists only chat-capable models", async () => {
    setup(() => sseResponse([]));
    await screen.findByRole("option", { name: "ollama/qwen3:8b (local)" });
    expect(screen.queryByRole("option", { name: /nomic-embed-text/ })).not.toBeInTheDocument();
  });

  it("streams a reply and shows measured usage, cost and the model used", async () => {
    const calls = setup(() => sseResponse([
      ["start", { model: "ollama/qwen3:8b", provider: "ollama", attempts: [] }],
      ["delta", { content: "Hello" }],
      ["delta", { content: " there" }],
      ["done", { finish_reason: "stop", usage: { prompt_tokens: 12, completion_tokens: 2, total_tokens: 14, estimated: false },
        cost: { usd: 0, currency: "USD", estimated: false }, latency_ms: 1500 }],
    ]));
    await sendMessage("Hi!");
    expect(await screen.findByText("Hello there")).toBeInTheDocument();
    expect(screen.getByText(/12 in · 2 out \(measured\)/)).toBeInTheDocument();
    expect(screen.getByText(/\$0/)).toBeInTheDocument();
    expect(calls[0]).toMatchObject({ model: "ollama/qwen3:8b", stream: true, fallback_models: [] });
    expect((calls[0]?.messages as { role: string }[]).map((m) => m.role)).toEqual(["system", "user"]);
  });

  it("sends the fallback model and shows when a fallback happened", async () => {
    const calls = setup(() => sseResponse([
      ["start", { model: "groq/llama", provider: "groq", attempts: [{ model: "ollama/qwen3:8b", error: "provider_unavailable" }] }],
      ["delta", { content: "From the fallback" }],
      ["done", { usage: { prompt_tokens: 5, completion_tokens: 3, total_tokens: 8, estimated: true },
        cost: { usd: null, currency: "USD", estimated: false }, latency_ms: 900 }],
    ]));
    await screen.findAllByRole("option", { name: "groq/llama" });
    fireEvent.change(screen.getByLabelText("Fallback model"), { target: { value: "groq/llama" } });
    await sendMessage("Hi");
    expect(await screen.findByText("From the fallback")).toBeInTheDocument();
    expect(screen.getByText("fallback after 1 failure")).toBeInTheDocument();
    expect(screen.getByText(/\(estimated\)/)).toBeInTheDocument();
    expect(screen.getByText(/unknown/)).toBeInTheDocument();
    expect(calls[0]?.fallback_models).toEqual(["groq/llama"]);
  });

  it("shows a readable error instead of raw provider output", async () => {
    setup(() => sseResponse([["error", { code: "provider_auth_failed", message: "x", attempts: [] }]]));
    await sendMessage("Hi");
    expect(await screen.findByText("the provider rejected its API key")).toBeInTheDocument();
  });

  it("renders model output as text, never as HTML", async () => {
    setup(() => sseResponse([
      ["start", { model: "ollama/qwen3:8b", provider: "ollama", attempts: [] }],
      ["delta", { content: "<img src=x onerror=alert(1)>" }],
      ["done", { usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2, estimated: false },
        cost: { usd: 0, currency: "USD", estimated: false }, latency_ms: 1 }],
    ]));
    await sendMessage("Hi");
    await screen.findByText("<img src=x onerror=alert(1)>");
    expect(document.querySelector("img")).toBeNull();
  });

  it("can stop generation", async () => {
    let abortSignal: AbortSignal | undefined;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/models") return Response.json(MODELS);
      abortSignal = init?.signal ?? undefined;
      return new Promise<Response>((_, reject) => {
        init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
      });
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><Playground /></QueryClientProvider>);
    await sendMessage("Write a long story");
    fireEvent.click(await screen.findByRole("button", { name: "Stop generating" }));
    await waitFor(() => expect(abortSignal?.aborted).toBe(true));
    expect(await screen.findByText(/Interrupted: Stopped/)).toBeInTheDocument();
  });
});
