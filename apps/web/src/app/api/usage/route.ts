import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";

export async function GET(request: Request): Promise<Response> {
  await connection();
  const raw = Number(new URL(request.url).searchParams.get("days") ?? "30");
  const days = Number.isInteger(raw) && raw >= 1 && raw <= 366 ? raw : 30;
  return proxyToGateway(`/api/v1/usage/summary?days=${days}`, { timeoutMs: 15_000 });
}
