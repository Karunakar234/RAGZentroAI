import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function POST(_request: Request, ctx: RouteContext<"/api/orchestrations/[id]/stop">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("orchestration");
  return proxyToGateway(`/api/v1/orchestrations/${id}/stop`, { method: "POST", timeoutMs: 15_000 });
}
