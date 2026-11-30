import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";
import { isUuid } from "@/lib/ids";

export async function GET(request: Request): Promise<Response> {
  await connection();
  const kb = new URL(request.url).searchParams.get("knowledge_base_id");
  const query = kb && isUuid(kb) ? `?knowledge_base_id=${kb}` : "";
  return proxyToGateway(`/api/v1/orchestrations${query}`, { timeoutMs: 15_000 });
}
