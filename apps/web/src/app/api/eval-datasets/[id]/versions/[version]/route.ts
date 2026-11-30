import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

export async function GET(_request: Request, ctx: RouteContext<"/api/eval-datasets/[id]/versions/[version]">): Promise<Response> {
  const { id, version } = await ctx.params;
  if (!isUuid(id)) return invalidId("item");
  if (!/^[0-9]{1,6}$/.test(version)) return invalidId("version");
  return proxyToGateway(`/api/v1/eval-datasets/${id}/versions/${version}`, { timeoutMs: 15000 });
}
