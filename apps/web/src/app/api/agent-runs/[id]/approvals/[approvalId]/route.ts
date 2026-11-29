import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** Approve or deny a run's pending action; the run then continues (streamed when "stream": true). */
export async function POST(request: Request, ctx: RouteContext<"/api/agent-runs/[id]/approvals/[approvalId]">): Promise<Response> {
  const { id, approvalId } = await ctx.params;
  if (!isUuid(id)) return invalidId("agent run");
  if (!isUuid(approvalId)) return invalidId("approval");
  return proxyToGateway(`/api/v1/agent-runs/${id}/approvals/${approvalId}`, { method: "POST", body: await request.text(), signal: request.signal });
}
