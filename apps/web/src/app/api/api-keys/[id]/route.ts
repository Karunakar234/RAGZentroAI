import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function DELETE(_request: Request, ctx: RouteContext<"/api/api-keys/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("API key");
  return proxyToGateway(`/api/v1/api-keys/${id}`, { method: "DELETE", timeoutMs: 15_000 });
}
