import { proxyToGateway } from "@/lib/gateway";

export async function GET(): Promise<Response> {
  return proxyToGateway("/api/v1/memories/export", { timeoutMs: 30_000 });
}
