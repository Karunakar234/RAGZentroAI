import { proxyToGateway } from "@/lib/gateway";
import { invalidId, isUuid } from "@/lib/ids";

const MAX_DATA_BYTES = 20 * 1_048_576;

/** CSV/TSV/XLSX upload: the browser sends the raw bytes with ?filename= (and optionally &name=). */
export async function POST(request: Request, ctx: RouteContext<"/api/knowledge-bases/[id]/data-sources/upload">): Promise<Response> {
  const { id } = await ctx.params;
  if (!isUuid(id)) return invalidId("knowledge base");
  const params = new URL(request.url).searchParams;
  const filename = params.get("filename") ?? "";
  const name = params.get("name");
  if (!filename.trim() || filename.length > 255 || (name !== null && (!name.trim() || name.length > 200))) {
    return Response.json({ title: "Invalid name", status: 400 }, { status: 400 });
  }
  const declared = Number(request.headers.get("content-length") ?? "NaN");
  if (!Number.isFinite(declared)) {
    return Response.json({ title: "Content-Length required", status: 411 }, { status: 411 });
  }
  if (declared > MAX_DATA_BYTES) {
    return Response.json({ title: "File too large", status: 413, detail: "Data files may be at most 20 MB." }, { status: 413 });
  }
  const binary = await request.arrayBuffer();
  const query = `filename=${encodeURIComponent(filename)}${name ? `&name=${encodeURIComponent(name)}` : ""}`;
  return proxyToGateway(`/api/v1/knowledge-bases/${id}/data-sources/upload?${query}`, {
    method: "POST", binary, timeoutMs: 120_000,
  });
}
