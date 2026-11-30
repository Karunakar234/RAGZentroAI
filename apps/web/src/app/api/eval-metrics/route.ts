import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";

export async function GET(): Promise<Response> {
  await connection();
  return proxyToGateway(`/api/v1/eval-metrics`, { timeoutMs: 15000 });
}
