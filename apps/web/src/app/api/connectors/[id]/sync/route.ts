import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function POST(_request: Request, ctx: RouteContext<"/api/connectors/[id]/sync">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("connector");
  return proxyToGateway(`/api/v1/connectors/${id}/sync`, { method: "POST", timeoutMs: 15_000 });
}
