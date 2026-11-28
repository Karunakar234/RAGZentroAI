import { BookOpen, Cpu, Database, ShieldCheck } from "lucide-react";

import { SystemStatus } from "@/components/system-status";
import { Badge } from "@/components/ui/badge";
import { Card, CardDescription, CardTitle } from "@/components/ui/card";
import { CURRENT_RELEASE, RELEASES } from "@/lib/navigation";

const FOUNDATION = [
  { icon: Cpu, title: "Local-first AI", text: "Runs on Ollama with no paid APIs. Cloud providers stay optional." },
  { icon: Database, title: "PostgreSQL + pgvector", text: "Vector, full-text and tenant-isolated storage from day one." },
  { icon: ShieldCheck, title: "Secure by default", text: "Deny-by-default API, row-level security and no secrets in logs." },
  { icon: BookOpen, title: "Learn as you build", text: "12 runnable tutorials in /tutorials explain every core technique." },
];

export default function HomePage() {
  const done = RELEASES.indexOf(CURRENT_RELEASE) + 1;

  return (
    <div className="space-y-6">
      <section>
        <Badge tone="accent">Release {CURRENT_RELEASE} · Document ingestion &amp; indexing</Badge>
        <h1 className="mt-3 text-3xl font-semibold tracking-tight md:text-4xl">
          One Platform.{" "}
          <span className="bg-gradient-to-r from-accent to-accent-2 bg-clip-text text-transparent">Unlimited AI Intelligence.</span>
        </h1>
        <p className="mt-2 max-w-2xl text-muted">
          RAGZentro AI is an open-source RAG and agentic AI platform. Chat with local or cloud models in the
          Playground, connect providers with your own keys, and track every token. More modules unlock release by release.
        </p>
      </section>

      <div className="grid gap-6 lg:grid-cols-5">
        <div className="lg:col-span-3">
          <SystemStatus />
        </div>
        <Card className="lg:col-span-2">
          <CardTitle>Roadmap progress</CardTitle>
          <CardDescription>
            Release {done} of {RELEASES.length}. A release counts only after its acceptance criteria are verified.
          </CardDescription>
          <ol className="mt-4 grid grid-cols-5 gap-1.5" aria-label="Releases">
            {RELEASES.map((r, i) => (
              <li key={r} title={r}
                className={i < done ? "h-2 rounded-full bg-gradient-to-r from-accent to-accent-2" : "h-2 rounded-full bg-fg/10"}>
                <span className="sr-only">{r} {i < done ? "complete" : "planned"}</span>
              </li>
            ))}
          </ol>
          <p className="mt-3 text-xs text-muted">Next: v0.3: Document ingestion &amp; indexing</p>
        </Card>
      </div>

      <section aria-label="Platform foundations" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {FOUNDATION.map(({ icon: Icon, title, text }) => (
          <Card key={title}>
            <Icon aria-hidden="true" className="h-5 w-5 text-accent-2" />
            <CardTitle className="mt-3">{title}</CardTitle>
            <CardDescription>{text}</CardDescription>
          </Card>
        ))}
      </section>
    </div>
  );
}
