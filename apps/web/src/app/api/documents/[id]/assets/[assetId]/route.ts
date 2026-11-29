import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

/** A document image (PNG re-encoded by the server). Served same-origin so <img> needs no credentials. */
export async function GET(_request: Request, ctx: RouteContext<"/api/documents/[id]/assets/[assetId]">): Promise<Response> {
  const { id, assetId } = await ctx.params;
  if (!isUuid(id)) return invalidId("document");
  if (!isUuid(assetId)) return invalidId("image");
  const res = await proxyToGateway(`/api/v1/documents/${id}/assets/${assetId}`, { timeoutMs: 30_000 });
  if (!res.ok || res.headers.get("Content-Type") !== "image/png") return res.ok ? new Response(null, { status: 502 }) : res;
  const headers = new Headers(res.headers);
  headers.set("X-Content-Type-Options", "nosniff");
  headers.set("Content-Security-Policy", "default-src 'none'; sandbox");
  headers.set("Cache-Control", "private, max-age=3600");
  return new Response(res.body, { status: 200, headers });
}
