import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";

export async function GET(): Promise<Response> {
  await connection();
  return proxyToGateway("/api/v1/api-keys", { timeoutMs: 15_000 });
}

/** The response holds the new key once; it is sent with Cache-Control: no-store and never stored here. */
export async function POST(request: Request): Promise<Response> {
  return proxyToGateway("/api/v1/api-keys", { method: "POST", body: await request.text(), timeoutMs: 15_000 });
}
