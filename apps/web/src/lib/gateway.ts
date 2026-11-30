import "server-only";

/**
 * Server-side client for the api-gateway (backend-for-frontend).
 * The gateway URL and API key live only on the server; the browser never sees them.
 */

const MAX_BODY_BYTES = 1_048_576;
/** Document uploads (raw bytes). Must match the gateway's KnowledgeController limit. */
export const MAX_UPLOAD_BYTES = 50 * 1_048_576;

export function gatewayBase(): string {
  return (process.env.RAGZ_API_URL ?? "http://localhost:8080").replace(/\/+$/, "");
}

function authHeaders(): Record<string, string> {
  const key = process.env.RAGZ_API_KEY;
  return key ? { Authorization: `Bearer ${key}` } : {};
}

function problem(status: number, title: string, detail: string, correlationId: string): Response {
  return Response.json(
    { type: "about:blank", title, status, detail },
    { status, headers: { "Content-Type": "application/problem+json", "Cache-Control": "no-store", "X-Correlation-ID": correlationId } },
  );
}

export interface ProxyOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  /** Body forwarded as JSON (already-serialized). */
  body?: string;
  /** Raw bytes forwarded as application/octet-stream (document uploads). */
  binary?: ArrayBuffer;
  /** Abort the upstream call when the browser disconnects (important for streaming). */
  signal?: AbortSignal;
  /** Overall timeout; omit for streaming responses. */
  timeoutMs?: number;
}

/** Forward to the gateway and return its response (status, content type and body streamed through). */
export async function proxyToGateway(path: string, options: ProxyOptions = {}): Promise<Response> {
  const correlationId = crypto.randomUUID().replaceAll("-", "");
  if (options.body !== undefined && new TextEncoder().encode(options.body).length > MAX_BODY_BYTES) {
    return problem(413, "Request too large", "The request body exceeds 1 MiB.", correlationId);
  }
  if (options.binary !== undefined && options.binary.byteLength > MAX_UPLOAD_BYTES) {
    return problem(413, "File too large", "Files may be at most 50 MB.", correlationId);
  }
  const signals = [options.signal, options.timeoutMs ? AbortSignal.timeout(options.timeoutMs) : undefined]
    .filter((s): s is AbortSignal => s !== undefined);
  try {
    const upstream = await fetch(`${gatewayBase()}${path}`, {
      method: options.method ?? "GET",
      headers: {
        Accept: "application/json, text/event-stream",
        "X-Correlation-ID": correlationId,
        ...authHeaders(),
        ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...(options.binary !== undefined ? { "Content-Type": "application/octet-stream" } : {}),
      },
      body: options.body ?? options.binary,
      cache: "no-store",
      signal: signals.length ? AbortSignal.any(signals) : undefined,
    });
    const headers = new Headers({ "Cache-Control": "no-store", "X-Correlation-ID": correlationId });
    const type = upstream.headers.get("Content-Type");
    if (type) headers.set("Content-Type", type);
    const disposition = upstream.headers.get("Content-Disposition");
    if (disposition?.startsWith("attachment;")) headers.set("Content-Disposition", disposition); // exports (v0.15)
    if (upstream.status === 401) {
      return problem(401, "Not authorized",
        "The web server's RAGZ_API_KEY is missing or does not match the gateway's key.", correlationId);
    }
    return new Response(upstream.status === 204 ? null : upstream.body, { status: upstream.status, headers });
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError" && options.signal?.aborted) {
      return new Response(null, { status: 499 }); // client went away; nothing to send
    }
    const timedOut = error instanceof Error && error.name === "TimeoutError";
    return problem(timedOut ? 504 : 502, "Gateway unavailable",
      timedOut ? "The API gateway timed out." : "The API gateway could not be reached.", correlationId);
  }
}
