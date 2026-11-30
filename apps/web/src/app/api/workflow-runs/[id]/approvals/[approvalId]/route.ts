import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";


export async function POST(request: Request, ctx: RouteContext<"/api/workflow-runs/[id]/approvals/[approvalId]">): Promise<Response> {
  const { id, approvalId } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  if (!isUuid(approvalId)) return invalidId("approval");
  return proxyToGateway(`/api/v1/workflow-runs/${id}/approvals/${approvalId}`, { method: "POST", body: await request.text(), timeoutMs: 15000 });
}
