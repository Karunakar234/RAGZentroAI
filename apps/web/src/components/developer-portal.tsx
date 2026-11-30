"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, Copy, KeyRound } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";

import { fieldClass } from "@/components/knowledge-bases";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { getJson } from "@/lib/knowledge";
import { cn } from "@/lib/utils";
import { curlExample, groupByTag, type OpenApiDoc, type Operation, operations } from "@/lib/workspace";

const METHOD_TONE: Record<string, "ok" | "accent" | "warn" | "bad" | "neutral"> = {
  GET: "ok", POST: "accent", PUT: "warn", PATCH: "warn", DELETE: "bad",
};

const TS_SNIPPET = `import { RagzentroClient } from "@ragzentro/sdk";

const client = new RagzentroClient({ baseUrl: process.env.RAGZ_API_URL!, apiKey: process.env.RAGZ_API_KEY! });
const kbs = await client.knowledge.list();
for await (const event of client.stream("POST", \`/api/v1/knowledge-bases/\${kbs.data[0].id}/chat\`,
  { message: "What is the refund window?", model: "ollama/qwen3:8b" })) {
  if (event.event === "delta") process.stdout.write(String(event.data.content));
}`;

const PY_SNIPPET = `from ragzentro import Client

client = Client(base_url=os.environ["RAGZ_API_URL"], api_key=os.environ["RAGZ_API_KEY"])
kbs = client.knowledge.list()
for event in client.stream("POST", f"/api/v1/knowledge-bases/{kbs['data'][0]['id']}/chat",
                           {"message": "What is the refund window?", "model": "ollama/qwen3:8b"}):
    if event.event == "delta":
        print(event.data["content"], end="")`;

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button variant="ghost" size="sm" aria-label={label} onClick={() => {
      void navigator.clipboard.writeText(text).then(() => setCopied(true), () => setCopied(false));
    }}>
      {copied ? <Check aria-hidden="true" className="h-3.5 w-3.5" /> : <Copy aria-hidden="true" className="h-3.5 w-3.5" />}
      {copied ? "Copied" : "Copy"}
    </Button>
  );
}

function Code({ text, label }: { text: string; label: string }) {
  return (
    <div className="relative min-w-0">
      <pre aria-label={label} tabIndex={0} className="overflow-x-auto rounded-lg bg-glass-strong p-3 pr-20 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50"><code>{text}</code></pre>
      <div className="absolute right-1 top-1"><CopyButton text={text} label={`Copy ${label}`} /></div>
    </div>
  );
}

export function DeveloperPortal() {
  const spec = useQuery({ queryKey: ["openapi"], queryFn: () => getJson<OpenApiDoc>("/api/openapi"), staleTime: 300_000 });
  const [filter, setFilter] = useState("");
  const [picked, setPicked] = useState<Operation | null>(null);
  const ops = useMemo(() => (spec.data ? operations(spec.data) : []), [spec.data]);
  const shown = useMemo(() => {
    const f = filter.trim().toLowerCase();
    return groupByTag(f ? ops.filter((o) => `${o.method} ${o.path} ${o.summary} ${o.tag}`.toLowerCase().includes(f)) : ops);
  }, [ops, filter]);

  return (
    <div className="space-y-4">
      <Card className="space-y-2">
        <CardTitle className="text-base">Getting started</CardTitle>
        <CardDescription>
          The public API is the gateway (<code>/api/v1</code>). Authenticate with <code>Authorization: Bearer &lt;key&gt;</code>;
          errors are RFC 9457 problem details, and every response carries <code>X-Correlation-ID</code>. Chat, agent and
          multi-agent runs stream Server-Sent Events.
        </CardDescription>
        <Link href="/api-keys" className="inline-flex items-center gap-1 text-sm text-accent underline">
          <KeyRound aria-hidden="true" className="h-4 w-4" /> Create an API key
        </Link>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="min-w-0 space-y-2">
          <CardTitle className="text-sm">TypeScript SDK <span className="font-normal text-muted">(sdks/typescript, no dependencies)</span></CardTitle>
          <Code text={TS_SNIPPET} label="TypeScript example" />
        </Card>
        <Card className="min-w-0 space-y-2">
          <CardTitle className="text-sm">Python SDK <span className="font-normal text-muted">(sdks/python, standard library only)</span></CardTitle>
          <Code text={PY_SNIPPET} label="Python example" />
        </Card>
      </div>

      <Card className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle className="text-base">API reference</CardTitle>
          {spec.data?.info?.version && <Badge>{spec.data.info.version}</Badge>}
          <span className="text-xs text-muted">{ops.length} operations, generated from the gateway</span>
          <a className="ml-auto text-xs text-accent underline" href="/api/openapi" target="_blank" rel="noopener noreferrer">OpenAPI JSON</a>
        </div>
        <input aria-label="Filter operations" className={fieldClass} placeholder="Filter, e.g. prompts or POST" value={filter} onChange={(e) => setFilter(e.target.value)} />
        {spec.isPending && <p className="text-sm text-muted">Loading the API reference…</p>}
        {spec.isError && <p role="alert" className="text-sm text-bad">The API reference could not be loaded: {spec.error.message}</p>}
        {picked && (
          <div className="space-y-2" role="region" aria-label="Example request">
            <p className="text-sm"><span className="font-medium">{picked.method} {picked.path}</span> · {picked.summary}</p>
            <Code text={curlExample(picked)} label="curl example" />
          </div>
        )}
        <div className="space-y-4">
          {shown.map(([tag, list]) => (
            <section key={tag} aria-label={tag}>
              <h2 className="mb-1 text-sm font-semibold">{tag}</h2>
              <ul className="space-y-1">
                {list.map((op) => (
                  <li key={`${op.method} ${op.path}`}>
                    <button type="button" onClick={() => setPicked(op)}
                      className={cn("flex w-full items-baseline gap-2 rounded-lg px-2 py-1 text-left text-sm hover:bg-glass-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                        picked === op && "bg-glass-strong")}>
                      <Badge tone={METHOD_TONE[op.method] ?? "neutral"} className="w-16 justify-center font-mono">{op.method}</Badge>
                      <code className="min-w-0 break-all text-xs">{op.path}</code>
                      <span className="hidden truncate text-xs text-muted sm:inline">{op.summary}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      </Card>
    </div>
  );
}
