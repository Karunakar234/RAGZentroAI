import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(_request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}`, { timeoutMs: 15_000 });
}

export async function DELETE(_request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}`, { method: "DELETE", timeoutMs: 60_000 });
}

export async function PATCH(request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  // changing the embedding model probes it once, which can be slow on a cold model
  return proxyToGateway(`/api/v1/knowledge-bases/${id}`, { method: "PATCH", body: await request.text(), timeoutMs: 120_000 });
}
