import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function PATCH(request: Request, ctx: RouteContext<"/api/mcp-servers/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("MCP server");
  return proxyToGateway(`/api/v1/mcp-servers/${id}`, { method: "PATCH", body: await request.text(), timeoutMs: 15_000 });
}

export async function DELETE(_request: Request, ctx: RouteContext<"/api/mcp-servers/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("MCP server");
  return proxyToGateway(`/api/v1/mcp-servers/${id}`, { method: "DELETE", timeoutMs: 15_000 });
}
