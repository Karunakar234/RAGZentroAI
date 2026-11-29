import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(_request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/graph/entities/[entityId]">): Promise<Response> {
  const { id, entityId } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  if (!isUuid(entityId)) return invalidId("entity");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/graph/entities/${entityId}`, { timeoutMs: 15_000 });
}
