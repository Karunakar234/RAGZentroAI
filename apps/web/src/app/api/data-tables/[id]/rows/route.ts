import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(request: Request, ctx: RouteContext<"/api/data-tables/[id]/rows">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("table");
  const limit = Number(new URL(request.url).searchParams.get("limit") ?? "50");
  if (!Number.isInteger(limit) || limit < 1 || limit > 200) {
    return Response.json({ title: "Invalid limit", status: 400 }, { status: 400 });
  }
  return proxyToGateway(`/api/v1/data-tables/${id}/rows?limit=${limit}`, { timeoutMs: 15_000 });
}
