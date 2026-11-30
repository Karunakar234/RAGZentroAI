import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";

export async function GET(request: Request): Promise<Response> {
  await connection();
  const q = new URL(request.url).searchParams.get("q")?.slice(0, 100);
  return proxyToGateway(`/api/v1/prompts${q ? `?q=${encodeURIComponent(q)}` : ""}`, { timeoutMs: 15_000 });
}

export async function POST(request: Request): Promise<Response> {
  return proxyToGateway("/api/v1/prompts", { method: "POST", body: await request.text(), timeoutMs: 15_000 });
}
