import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function POST(request: Request, ctx: RouteContext<"/api/orchestrations/[id]/resume">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("orchestration");
  return proxyToGateway(`/api/v1/orchestrations/${id}/resume`, { method: "POST", body: await request.text(), signal: request.signal });
}
