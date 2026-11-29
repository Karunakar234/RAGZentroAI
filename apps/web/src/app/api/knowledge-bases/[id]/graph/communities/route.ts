import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(_request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/graph/communities">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/graph/communities`, { timeoutMs: 15_000 });
}

/** Rebuilds topic summaries: one model call per community, so it can take a while. */
export async function POST(request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/graph/communities">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/graph/communities`, { method: "POST", body: await request.text(), signal: request.signal });
}
