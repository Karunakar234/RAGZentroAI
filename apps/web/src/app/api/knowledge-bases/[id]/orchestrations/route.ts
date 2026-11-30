import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** Starts a multi-agent run and streams its events (SSE); aborting the browser request stops it upstream. */
export async function POST(request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/orchestrations">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/orchestrations`, { method: "POST", body: await request.text(), signal: request.signal });
}
