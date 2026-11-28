import { MAX_UPLOAD_BYTES, proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

type Ctx = RouteContext<"/api/knowledge-bases/[id]/documents">;

export async function GET(_request: Request, ctx: Ctx): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/documents`, { timeoutMs: 15_000 });
}

/** Upload: the browser sends the raw file bytes with ?filename=. */
export async function POST(request: Request, ctx: Ctx): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  const filename = new URL(request.url).searchParams.get("filename") ?? "";
  if (!filename.trim() || filename.length > 255) {
    return Response.json({ title: "Invalid file name", status: 400 }, { status: 400 });
  }
  const declared = Number(request.headers.get("content-length") ?? "NaN");
  if (!Number.isFinite(declared)) {
    return Response.json({ title: "Content-Length required", status: 411 }, { status: 411 });
  }
  if (declared > MAX_UPLOAD_BYTES) {
    return Response.json({ title: "File too large", status: 413, detail: "Files may be at most 50 MB." }, { status: 413 });
  }
  const binary = await request.arrayBuffer();
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/documents?filename=${encodeURIComponent(filename)}`, {
    method: "POST", binary, timeoutMs: 300_000,
  });
}
