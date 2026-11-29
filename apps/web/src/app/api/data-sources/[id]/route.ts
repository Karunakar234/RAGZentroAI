import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function DELETE(_request: Request, ctx: RouteContext<"/api/data-sources/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("data source");
  return proxyToGateway(`/api/v1/data-sources/${id}`, { method: "DELETE", timeoutMs: 30_000 });
}
