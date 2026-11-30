import { proxyToGateway } from "@/lib/gateway";

export async function GET(request: Request): Promise<Response> {
  const params = new URL(request.url).searchParams;
  const query = new URLSearchParams();
  for (const key of ["q", "kind", "history"]) {
    const value = params.get(key);
    if (value) query.set(key, value.slice(0, 200));
  }
  return proxyToGateway(`/api/v1/memories?${query.toString()}`, { timeoutMs: 15_000 });
}

/** Deletes ALL of the user's memories (hard delete). */
export async function DELETE(): Promise<Response> {
  return proxyToGateway("/api/v1/memories", { method: "DELETE", timeoutMs: 15_000 });
}
