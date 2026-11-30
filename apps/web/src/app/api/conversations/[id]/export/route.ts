import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** Download as Markdown (default) or JSON. */
export async function GET(request: Request, ctx: RouteContext<"/api/conversations/[id]/export">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("conversation");
  const format = new URL(request.url).searchParams.get("format") === "json" ? "json" : "markdown";
  return proxyToGateway(`/api/v1/conversations/${id}/export?format=${format}`, { timeoutMs: 30_000 });
}
