import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function POST(request: Request, ctx: RouteContext<"/api/prompts/[id]/render">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("prompt");
  return proxyToGateway(`/api/v1/prompts/${id}/render`, { method: "POST", body: await request.text(), timeoutMs: 15_000 });
}
