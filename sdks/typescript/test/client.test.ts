// Unit tests with a fake fetch: auth header, query strings, path encoding, problem errors, SSE parsing.
import assert from "node:assert/strict";
import { test } from "node:test";

import { OPERATION_COUNT, parseSse, RagzentroClient, RagzentroError } from "../src/index.ts";

type Call = { url: string; init: RequestInit };

function fake(respond: (call: Call) => Response) {
  const calls: Call[] = [];
  const fetch = (async (url: string, init: RequestInit) => {
    const call = { url, init };
    calls.push(call);
    return respond(call);
  }) as unknown as typeof globalThis.fetch;
  return { calls, fetch };
}

test("requests carry the key, JSON bodies and encoded path/query values", async () => {
  const f = fake(() => Response.json({ ok: true }));
  const c = new RagzentroClient({ baseUrl: "https://gw.example/", apiKey: "rgz_x", fetch: f.fetch });
  assert.deepEqual(await c.request("POST", "/api/v1/prompts", { body: { name: "a" }, query: { q: "a b", skip: undefined } }), { ok: true });
  assert.equal(f.calls[0].url, "https://gw.example/api/v1/prompts?q=a+b");
  const headers = f.calls[0].init.headers as Record<string, string>;
  assert.equal(headers.Authorization, "Bearer rgz_x");
  assert.equal(headers["Content-Type"], "application/json");
  assert.equal(f.calls[0].init.body, '{"name":"a"}');
});

test("problem details become RagzentroError with the correlation id", async () => {
  const f = fake(() => new Response(JSON.stringify({ title: "Not found", detail: "No such prompt." }),
    { status: 404, headers: { "Content-Type": "application/problem+json", "X-Correlation-ID": "abc" } }));
  const c = new RagzentroClient({ baseUrl: "https://gw", apiKey: "k", fetch: f.fetch });
  await assert.rejects(c.request("GET", "/api/v1/prompts/x"), (e: unknown) =>
    e instanceof RagzentroError && e.status === 404 && e.detail === "No such prompt." && e.correlationId === "abc");
});

test("204 returns undefined", async () => {
  const f = fake(() => new Response(null, { status: 204 }));
  const c = new RagzentroClient({ baseUrl: "https://gw", apiKey: "k", fetch: f.fetch });
  assert.equal(await c.request("DELETE", "/api/v1/prompts/x"), undefined);
});

test("SSE is parsed across chunk boundaries, CRLF and multi-line data", async () => {
  const parts = ["event: start\ndata: {\"a\":1}\n", "\nevent: delta\r\ndata: {\"content\":", "\"hi\"}\r\n\r\n", "data: {\"x\":\n", "data: 2}\n\n"];
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const p of parts) controller.enqueue(new TextEncoder().encode(p));
      controller.close();
    },
  });
  const events = [];
  for await (const e of parseSse(body)) events.push(e);
  assert.deepEqual(events, [
    { event: "start", data: { a: 1 } },
    { event: "delta", data: { content: "hi" } },
    { event: "message", data: { x: 2 } },
  ]);
});

test("generated namespaces build paths from their parameters", { skip: OPERATION_COUNT === 0 && "no snapshot yet" }, async () => {
  const f = fake(() => Response.json({}));
  const c = new RagzentroClient({ baseUrl: "https://gw", apiKey: "k", fetch: f.fetch });
  await c.prompts.addVersion("a/b c", { template: "x" });
  assert.equal(f.calls[0].url, "https://gw/api/v1/prompts/a%2Fb%20c/versions");
  assert.equal(f.calls[0].init.method, "POST");
});

test("missing options are refused", () => {
  assert.throws(() => new RagzentroClient({ baseUrl: "", apiKey: "k" }));
  assert.throws(() => new RagzentroClient({ baseUrl: "https://gw", apiKey: "" }));
});
