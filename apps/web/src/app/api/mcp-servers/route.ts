import { proxyToGateway } from "@/lib/gateway";

export async function GET(): Promise<Response> {
  return proxyToGateway("/api/v1/mcp-servers", { timeoutMs: 15_000 });
}

/** Connects (and lists tools of) a server; a token in the body is passed through, never stored here. */
export async function POST(request: Request): Promise<Response> {
  return proxyToGateway("/api/v1/mcp-servers", { method: "POST", body: await request.text(), timeoutMs: 60_000 });
}
