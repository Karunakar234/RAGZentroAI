import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(_request: Request, ctx: RouteContext<"/api/eval-datasets/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/eval-datasets/${id}`, { timeoutMs: 15000 });
}

export async function PATCH(request: Request, ctx: RouteContext<"/api/eval-datasets/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/eval-datasets/${id}`, { method: "PATCH", body: await request.text(), timeoutMs: 15000 });
}

export async function DELETE(_request: Request, ctx: RouteContext<"/api/eval-datasets/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/eval-datasets/${id}`, { method: "DELETE", timeoutMs: 15000 });
}
