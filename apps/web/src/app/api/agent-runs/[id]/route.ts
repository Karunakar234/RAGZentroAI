import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(_request: Request, ctx: RouteContext<"/api/agent-runs/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("agent run");
  return proxyToGateway(`/api/v1/agent-runs/${id}`, { timeoutMs: 15_000 });
}

export async function DELETE(_request: Request, ctx: RouteContext<"/api/agent-runs/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("agent run");
  return proxyToGateway(`/api/v1/agent-runs/${id}`, { method: "DELETE", timeoutMs: 15_000 });
}
