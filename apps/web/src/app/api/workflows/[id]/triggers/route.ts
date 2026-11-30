import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";


export async function GET(_request: Request, ctx: RouteContext<"/api/workflows/[id]/triggers">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/workflows/${id}/triggers`, { timeoutMs: 15000 });
}

export async function POST(request: Request, ctx: RouteContext<"/api/workflows/[id]/triggers">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/workflows/${id}/triggers`, { method: "POST", body: await request.text(), timeoutMs: 15000 });
}
