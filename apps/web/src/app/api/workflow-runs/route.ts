import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";
import { isUuid } from "@/lib/ids";

export async function GET(request: Request): Promise<Response> {
  await connection();
  const wf = new URL(request.url).searchParams.get("workflow_id");
  return proxyToGateway(`/api/v1/workflow-runs${wf && isUuid(wf) ? `?workflow_id=${wf}` : ""}`, { timeoutMs: 15_000 });
}
