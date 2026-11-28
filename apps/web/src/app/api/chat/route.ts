import { proxyToGateway } from "@/lib/gateway";

/** Streams Server-Sent Events from the gateway; aborting the browser request aborts generation upstream. */
export async function POST(request: Request): Promise<Response> {
  const body = await request.text();
  return proxyToGateway("/api/v1/chat/completions", { method: "POST", body, signal: request.signal });
}
