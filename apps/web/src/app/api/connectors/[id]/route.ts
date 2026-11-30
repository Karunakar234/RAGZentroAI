import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

type Ctx = RouteContext<"/api/connectors/[id]">;

export async function GET(_request: Request, ctx: Ctx): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("connector");
  return proxyToGateway(`/api/v1/connectors/${id}`, { timeoutMs: 15_000 });
}

export async function PATCH(request: Request, ctx: Ctx): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("connector");
  return proxyToGateway(`/api/v1/connectors/${id}`, { method: "PATCH", body: await request.text(), timeoutMs: 15_000 });
}

export async function DELETE(request: Request, ctx: Ctx): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("connector");
  const docs = new URL(request.url).searchParams.get("delete_documents") === "true";
  return proxyToGateway(`/api/v1/connectors/${id}?delete_documents=${docs}`, { method: "DELETE", timeoutMs: 60_000 });
}
