import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";
import { isUuid } from "@/lib/ids";

export async function GET(request: Request): Promise<Response> {
  await connection();
  const p = new URL(request.url).searchParams.get("knowledge_base_id");
  return proxyToGateway(`/api/v1/eval-promotions${p && isUuid(p) ? `?knowledge_base_id=${p}` : ""}`, { timeoutMs: 15000 });
}
