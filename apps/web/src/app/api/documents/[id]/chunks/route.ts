import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(request: Request, ctx: RouteContext<"/api/documents/[id]/chunks">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("document");
  const params = new URL(request.url).searchParams;
  const limit = Math.min(200, Math.max(1, Number.parseInt(params.get("limit") ?? "50", 10) || 50));
  const offset = Math.min(1_000_000, Math.max(0, Number.parseInt(params.get("offset") ?? "0", 10) || 0));
  return proxyToGateway(`/api/v1/documents/${id}/chunks?limit=${limit}&offset=${offset}`, { timeoutMs: 15_000 });
}
