import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/graph/entities">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  const params = new URL(request.url).searchParams;
  const query = new URLSearchParams();
  const q = params.get("q")?.trim();
  if (q) query.set("q", q.slice(0, 200));
  const limit = Number(params.get("limit"));
  if (Number.isInteger(limit) && limit >= 1 && limit <= 500) query.set("limit", String(limit));
  const qs = query.toString();
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/graph/entities${qs ? `?${qs}` : ""}`, { timeoutMs: 15_000 });
}
