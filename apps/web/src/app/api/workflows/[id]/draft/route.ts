import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";


export async function PUT(request: Request, ctx: RouteContext<"/api/workflows/[id]/draft">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/workflows/${id}/draft`, { method: "PUT", body: await request.text(), timeoutMs: 15000 });
}
