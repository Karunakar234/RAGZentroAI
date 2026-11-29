import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** Streams the RAG answer (SSE); aborting the browser request aborts generation upstream. */
export async function POST(request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/chat">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/chat`, { method: "POST", body: await request.text(), signal: request.signal });
}
