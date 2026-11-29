import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function POST(request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/data-query">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/data-query`, {
    method: "POST", body: await request.text(), signal: request.signal, timeoutMs: 120_000,
  });
}
