import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(_request: Request, ctx: RouteContext<"/api/documents/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("document");
  return proxyToGateway(`/api/v1/documents/${id}`, { timeoutMs: 15_000 });
}

export async function DELETE(_request: Request, ctx: RouteContext<"/api/documents/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("document");
  return proxyToGateway(`/api/v1/documents/${id}`, { method: "DELETE", timeoutMs: 30_000 });
}
