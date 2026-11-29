import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function POST(_request: Request, ctx: RouteContext<"/api/data-sources/[id]/sync">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("data source");
  return proxyToGateway(`/api/v1/data-sources/${id}/sync`, { method: "POST", timeoutMs: 120_000 });
}
