// Runs the TypeScript SDK against a REAL running stack (CI Docker job):
//   RAGZ_API_URL=http://localhost:8080 RAGZ_API_KEY=<bootstrap key> RAGZ_KB=<kb id> node test/integration.ts
import assert from "node:assert/strict";

import { RagzentroClient, RagzentroError } from "../src/index.ts";

const baseUrl = process.env.RAGZ_API_URL!;
const admin = new RagzentroClient({ baseUrl, apiKey: process.env.RAGZ_API_KEY! });
const kb = process.env.RAGZ_KB!;

// an organization key created through the SDK, then used for everything else
const created = await admin.apiKeys.create({ name: "ts-sdk-integration", expires_in_days: 1 }) as { id: string; key: string };
assert.match(created.key, /^rgz_[0-9a-f]{32}_[0-9A-Za-z]{40}$/);
const client = new RagzentroClient({ baseUrl, apiKey: created.key });

const kbs = await client.knowledge.list() as { data: { id: string }[] };
assert.ok(kbs.data.some((k) => k.id === kb), "the smoke test's knowledge base is listed");

const prompt = await client.prompts.create({ name: `ts-sdk-${Date.now()}`, template: "How long do I have to ask for a {{thing}}?" }) as { id: string; variables: string[] };
assert.deepEqual(prompt.variables, ["thing"]);
const rendered = await client.prompts.render(prompt.id, { variables: { thing: "refund" } }) as { text: string };
assert.equal(rendered.text, "How long do I have to ask for a refund?");

const hits = await client.request<{ data: { content: string }[] }>("POST", `/api/v1/knowledge-bases/${kb}/search`, { body: { query: rendered.text, k: 2 } });
assert.ok(hits.data.length > 0 && typeof hits.data[0].content === "string", "search returns passages");

// streaming: a model that does not exist still yields a well-formed event stream ending in done
const events: string[] = [];
for await (const e of client.stream("POST", `/api/v1/knowledge-bases/${kb}/chat`, { message: rendered.text, model: "ollama/not-installed:1b" })) {
  events.push(e.event);
}
assert.ok(events.length > 0 && events.at(-1) === "done", `stream ended with done: ${events.join(",")}`);

await client.prompts.delete(prompt.id);
await assert.rejects(client.prompts.get(prompt.id), (e: unknown) => e instanceof RagzentroError && e.status === 404);
await admin.apiKeys.revoke(created.id);
await assert.rejects(client.knowledge.list(), (e: unknown) => e instanceof RagzentroError && e.status === 401);
console.log(`TypeScript SDK integration passed (${events.length} stream events: ${events.join(",")}).`);
