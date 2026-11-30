import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";


export async function PATCH(request: Request, ctx: RouteContext<"/api/workflow-triggers/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/workflow-triggers/${id}`, { method: "PATCH", body: await request.text(), timeoutMs: 15000 });
}

export async function DELETE(_request: Request, ctx: RouteContext<"/api/workflow-triggers/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/workflow-triggers/${id}`, { method: "DELETE", timeoutMs: 15000 });
}
