import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** {"enabled": bool, "read_only": bool}: read-only tools run in agents without an approval. */
export async function PATCH(request: Request, ctx: RouteContext<"/api/mcp-tools/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("MCP tool");
  return proxyToGateway(`/api/v1/mcp-tools/${id}`, { method: "PATCH", body: await request.text(), timeoutMs: 15_000 });
}
