import { connection } from "next/server";

import { proxyToGateway } from "@/lib/gateway";

export async function GET(): Promise<Response> {
  await connection();
  return proxyToGateway("/api/v1/knowledge-bases", { timeoutMs: 15_000 });
}

export async function POST(request: Request): Promise<Response> {
  // Creating a knowledge base probes the embedding model once, which can be slow on a cold model.
  return proxyToGateway("/api/v1/knowledge-bases", { method: "POST", body: await request.text(), timeoutMs: 120_000 });
}
