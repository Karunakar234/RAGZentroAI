import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";

export async function GET(): Promise<Response> {
  await connection();
  return proxyToGateway(`/api/v1/eval-datasets`, { timeoutMs: 15000 });
}

export async function POST(request: Request): Promise<Response> {
  return proxyToGateway(`/api/v1/eval-datasets`, { method: "POST", body: await request.text(), timeoutMs: 30000 });
}
