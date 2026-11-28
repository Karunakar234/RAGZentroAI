import { proxyToGateway } from "@/lib/gateway";
import { isUuid } from "@/lib/ids";

export async function DELETE(_request: Request, ctx: RouteContext<"/api/providers/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return Response.json({ title: "Invalid provider id", status: 400 }, { status: 400 });
  return proxyToGateway(`/api/v1/providers/${id}`, { method: "DELETE", timeoutMs: 15_000 });
}
