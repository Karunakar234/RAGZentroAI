import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";


export async function POST(_request: Request, ctx: RouteContext<"/api/workflow-runs/[id]/stop">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/workflow-runs/${id}/stop`, { method: "POST", timeoutMs: 15000 });
}
