import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** Starts an agent run and streams its steps (SSE); aborting the browser request stops the run upstream. */
export async function POST(request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/agent-runs">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/agent-runs`, { method: "POST", body: await request.text(), signal: request.signal });
}
