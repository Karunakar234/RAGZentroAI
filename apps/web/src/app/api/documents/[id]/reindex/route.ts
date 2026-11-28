import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function POST(_request: Request, ctx: RouteContext<"/api/documents/[id]/reindex">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("document");
  return proxyToGateway(`/api/v1/documents/${id}/reindex`, { method: "POST", timeoutMs: 15_000 });
}
