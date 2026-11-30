import { proxyToGateway } from "@/lib/gateway";

export async function GET(): Promise<Response> {
  return proxyToGateway("/api/v1/memory-settings", { timeoutMs: 15_000 });
}

export async function PUT(request: Request): Promise<Response> {
  return proxyToGateway("/api/v1/memory-settings", { method: "PUT", body: await request.text(), timeoutMs: 15_000 });
}
