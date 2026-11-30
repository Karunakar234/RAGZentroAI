import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function POST(request: Request, ctx: RouteContext<"/api/eval-promotions/[id]/decision">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  return proxyToGateway(`/api/v1/eval-promotions/${id}/decision`, { method: "POST", body: await request.text(), timeoutMs: 15000 });
}
