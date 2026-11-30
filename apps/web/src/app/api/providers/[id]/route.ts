import { proxyToGateway } from "@/lib/gateway";
import { isUuid } from "@/lib/ids";

export async function DELETE(_request: Request, ctx: RouteContext<"/api/providers/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return Response.json({ title: "Invalid provider id", status: 400 }, { status: 400 });
  return proxyToGateway(`/api/v1/providers/${id}`, { method: "DELETE", timeoutMs: 15_000 });
}

/** Edit in place: base URL, enabled, prices, replace or clear the API key (v0.15). */
export async function PATCH(request: Request, ctx: RouteContext<"/api/providers/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return Response.json({ title: "Invalid provider id", status: 400 }, { status: 400 });
  return proxyToGateway(`/api/v1/providers/${id}`, { method: "PATCH", body: await request.text(), timeoutMs: 15_000 });
}
