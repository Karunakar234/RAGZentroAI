import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(_request: Request, ctx: RouteContext<"/api/prompts/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("prompt");
  return proxyToGateway(`/api/v1/prompts/${id}`, { timeoutMs: 15_000 });
}

export async function PATCH(request: Request, ctx: RouteContext<"/api/prompts/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("prompt");
  return proxyToGateway(`/api/v1/prompts/${id}`, { method: "PATCH", body: await request.text(), timeoutMs: 15_000 });
}

export async function DELETE(_request: Request, ctx: RouteContext<"/api/prompts/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("prompt");
  return proxyToGateway(`/api/v1/prompts/${id}`, { method: "DELETE", timeoutMs: 15_000 });
}
