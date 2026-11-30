import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(request: Request, ctx: RouteContext<"/api/connectors/[id]/items">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("connector");
  const limit = Number(new URL(request.url).searchParams.get("limit") ?? "200");
  if (!Number.isInteger(limit) || limit < 1 || limit > 1000) {
    return Response.json({ title: "Invalid limit", status: 400 }, { status: 400 });
  }
  return proxyToGateway(`/api/v1/connectors/${id}/items?limit=${limit}`, { timeoutMs: 15_000 });
}
