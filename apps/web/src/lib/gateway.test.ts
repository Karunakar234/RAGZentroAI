import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));

import { proxyToGateway } from "./gateway";

describe("proxyToGateway (BFF)", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    process.env.RAGZ_API_URL = "http://gateway.internal:8080";
    process.env.RAGZ_API_KEY = "server-side-key-0123456789-abcdefghij";
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    fetchMock.mockReset();
  });

  it("adds the server-held API key and a correlation id, and streams the body through", async () => {
    fetchMock.mockResolvedValue(new Response("event: delta\ndata: {}\n\n", { headers: { "Content-Type": "text/event-stream" } }));
    const res = await proxyToGateway("/api/v1/chat/completions", { method: "POST", body: '{"model":"ollama/x"}' });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const headers = init.headers as Record<string, string>;
    expect(url).toBe("http://gateway.internal:8080/api/v1/chat/completions");
    expect(headers.Authorization).toBe("Bearer server-side-key-0123456789-abcdefghij");
    expect(headers["Content-Type"]).toBe("application/json");
    expect(headers["X-Correlation-ID"]).toMatch(/^[0-9a-f]{32}$/);
    expect(res.headers.get("Content-Type")).toBe("text/event-stream");
    expect(await res.text()).toContain("event: delta");
  });

  it("explains a key mismatch without leaking anything", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 401 }));
    const res = await proxyToGateway("/api/v1/models");
    expect(res.status).toBe(401);
    const text = await res.text();
    expect(text).toContain("RAGZ_API_KEY");
    expect(text).not.toContain("server-side-key");
  });

  it("rejects oversized bodies before calling the gateway", async () => {
    const res = await proxyToGateway("/api/v1/chat/completions", { method: "POST", body: "x".repeat(1_048_577) });
    expect(res.status).toBe(413);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("maps network failures and timeouts to 502/504 without internal addresses", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("connect ECONNREFUSED 10.1.2.3:8080"));
    const down = await proxyToGateway("/api/v1/models");
    expect(down.status).toBe(502);
    expect(await down.text()).not.toContain("10.1.2.3");
    fetchMock.mockRejectedValueOnce(Object.assign(new Error("t"), { name: "TimeoutError" }));
    expect((await proxyToGateway("/api/v1/models")).status).toBe(504);
  });

  it("passes 204 responses through without a body", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    const res = await proxyToGateway("/api/v1/providers/x", { method: "DELETE" });
    expect(res.status).toBe(204);
    expect(await res.text()).toBe("");
  });
});
