import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** Allow-list changes: {"enabled": bool, "columns": {"name": bool}}. */
export async function PATCH(request: Request, ctx: RouteContext<"/api/data-tables/[id]">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("table");
  return proxyToGateway(`/api/v1/data-tables/${id}`, { method: "PATCH", body: await request.text(), timeoutMs: 15_000 });
}
