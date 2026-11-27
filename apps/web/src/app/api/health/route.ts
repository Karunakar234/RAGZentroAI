import { connection } from "next/server";

import { gatewayUnreachable, normalizeGatewayHealth } from "@/lib/health";

/**
 * Backend-for-frontend proxy: the browser calls this route, and the server calls the
 * api-gateway. The gateway URL stays server-side (no CORS, nothing internal exposed).
 */
const TIMEOUT_MS = 5000;

export async function GET(): Promise<Response> {
  await connection(); // always evaluate at request time — never prerender health
  const base = (process.env.RAGZ_API_URL ?? "http://localhost:8080").replace(/\/+$/, "");
  const correlationId = crypto.randomUUID().replaceAll("-", "");
  const headers = { "Cache-Control": "no-store", "X-Correlation-ID": correlationId };

  try {
    const res = await fetch(`${base}/api/v1/health`, {
      headers: { Accept: "application/json", "X-Correlation-ID": correlationId },
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    const body: unknown = await res.json().catch(() => ({}));
    const health = normalizeGatewayHealth(body);
    return Response.json(health, { status: health.status === "down" ? 503 : 200, headers });
  } catch (error) {
    const reason = error instanceof Error && error.name === "TimeoutError" ? "timeout" : "unreachable";
    return Response.json(gatewayUnreachable(reason), { status: 503, headers });
  }
}
