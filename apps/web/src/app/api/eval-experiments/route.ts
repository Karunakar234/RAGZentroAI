import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";
import { isUuid } from "@/lib/ids";

export async function GET(request: Request): Promise<Response> {
  await connection();
  const p = new URL(request.url).searchParams.get("dataset_id");
  return proxyToGateway(`/api/v1/eval-experiments${p && isUuid(p) ? `?dataset_id=${p}` : ""}`, { timeoutMs: 15000 });
}

export async function POST(request: Request): Promise<Response> {
  return proxyToGateway(`/api/v1/eval-experiments`, { method: "POST", body: await request.text(), timeoutMs: 30000 });
}
