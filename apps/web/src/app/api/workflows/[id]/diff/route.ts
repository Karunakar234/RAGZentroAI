import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(request: Request, ctx: RouteContext<"/api/workflows/[id]/diff">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("workflow");
  const p = new URL(request.url).searchParams;
  const from = Number(p.get("from"));
  const to = Number(p.get("to"));
  if (!Number.isInteger(from) || !Number.isInteger(to) || from < 1 || to < 1) return invalidId("version");
  return proxyToGateway(`/api/v1/workflows/${id}/diff?from=${from}&to=${to}`, { timeoutMs: 15_000 });
}
