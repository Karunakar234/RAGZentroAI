import { proxyToGateway } from "@/lib/gateway";

export async function GET(): Promise<Response> {
  return proxyToGateway("/api/v1/connector-options", { timeoutMs: 15_000 });
}
