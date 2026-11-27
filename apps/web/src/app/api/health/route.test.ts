import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/server", () => ({ connection: vi.fn(async () => undefined) }));

import { GET } from "./route";

describe("GET /api/health (BFF proxy)", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    process.env.RAGZ_API_URL = "http://gateway.internal:8080/";
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    fetchMock.mockReset();
  });

  it("proxies the gateway, normalizes the body and forwards a correlation id", async () => {
    fetchMock.mockResolvedValue(Response.json({ status: "UP", version: "0.1.0", components: [] }));
    const res = await GET();
    expect(res.status).toBe(200);
    expect(res.headers.get("Cache-Control")).toBe("no-store");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://gateway.internal:8080/api/v1/health");
    const sentId = (init.headers as Record<string, string>)["X-Correlation-ID"];
    expect(sentId).toMatch(/^[0-9a-f]{32}$/);
    expect(res.headers.get("X-Correlation-ID")).toBe(sentId);
    expect((await res.json()).status).toBe("up");
  });

  it("returns 503 when the gateway reports DOWN", async () => {
    fetchMock.mockResolvedValue(Response.json({ status: "DOWN", components: [] }, { status: 503 }));
    expect((await GET()).status).toBe(503);
  });

  it("returns 503 with a safe reason when the gateway is unreachable", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed: connect ECONNREFUSED 10.0.0.5:8080"));
    const res = await GET();
    expect(res.status).toBe(503);
    const text = await res.text();
    expect(text).toContain("unreachable");
    expect(text).not.toContain("10.0.0.5"); // internal addresses never reach the browser
  });

  it("labels timeouts", async () => {
    fetchMock.mockRejectedValue(Object.assign(new Error("aborted"), { name: "TimeoutError" }));
    expect(await (await GET()).text()).toContain("timeout");
  });
});
