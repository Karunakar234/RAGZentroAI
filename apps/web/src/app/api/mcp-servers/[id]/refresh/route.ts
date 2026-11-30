import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function POST(_request: Request, ctx: RouteContext<"/api/mcp-servers/[id]/refresh">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("MCP server");
  return proxyToGateway(`/api/v1/mcp-servers/${id}/refresh`, { method: "POST", timeoutMs: 60_000 });
}
