import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** Approve or deny one agent's paused action; the whole run then continues (streamed). */
export async function POST(request: Request, ctx: RouteContext<"/api/orchestrations/[id]/approvals/[approvalId]">): Promise<Response> {
  const { id, approvalId } = await ctx.params;
  if (!isUuid(id)) return invalidId("orchestration");
  if (!isUuid(approvalId)) return invalidId("approval");
  return proxyToGateway(`/api/v1/orchestrations/${id}/approvals/${approvalId}`, { method: "POST", body: await request.text(), signal: request.signal });
}
