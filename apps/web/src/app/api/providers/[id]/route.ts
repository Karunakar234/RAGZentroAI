import { proxyToGateway } from "@/lib/gateway";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function DELETE(_request: Request, ctx: RouteContext<"/api/providers/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!UUID.test(id)) return Response.json({ title: "Invalid provider id", status: 400 }, { status: 400 });
  return proxyToGateway(`/api/v1/providers/${id}`, { method: "DELETE", timeoutMs: 15_000 });
}
