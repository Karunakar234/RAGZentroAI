import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** Imports a read-only snapshot. The connection string is passed through, never logged or returned. */
export async function POST(request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/data-sources/postgres">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/data-sources/postgres`, {
    method: "POST", body: await request.text(), timeoutMs: 120_000,
  });
}
