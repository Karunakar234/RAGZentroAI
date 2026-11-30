import assert from "node:assert/strict";
import { test } from "node:test";

import { normalize, operations, renderPy, renderTs } from "./generate.mjs";

const spec = {
  servers: [{ url: "http://localhost:41234" }],
  info: { title: "RAGZentro AI API", version: "0.15.0" },
  paths: {
    "/api/v1/prompts": { get: { tags: ["Prompts"], operationId: "list_2", summary: "List prompts", parameters: [{ name: "q", in: "query" }, { name: "limit", in: "query" }] },
      post: { tags: ["Prompts"], operationId: "create", summary: "Create" } },
    "/api/v1/prompts/{id}/versions": { post: { tags: ["Prompts"], operationId: "addVersion" } },
    "/api/v1/api-keys": { get: { tags: ["API keys"], operationId: "list" } },
    "/api/v1/conversations/{id}/export": { get: { tags: ["Chat"], operationId: "export" } },
    "/api/v1/conversations": { get: { tags: ["Chat"], operationId: "list_1" } },
    "/api/v1/agent-runs": { get: { tags: ["Chat"], operationId: "list_3" } },
    "/v3/api-docs": { get: { operationId: "docs" } },
  },
};

test("normalize drops volatile fields and sorts keys", () => {
  const n = normalize(spec);
  assert.equal(n.servers, undefined);
  assert.deepEqual(n.info, { title: "RAGZentro AI API" });
  assert.deepEqual(Object.keys(n), [...Object.keys(n)].sort());
});

test("operations get stable, unique names per namespace and skip non-API paths", () => {
  const ops = operations(normalize(spec));
  const names = ops.map((o) => `${o.namespace}.${o.name}`);
  assert.deepEqual(names.sort(), ["apiKeys.list", "chat.export", "chat.list", "chat.listConversations", "prompts.addVersion", "prompts.create", "prompts.list"].sort());
  assert.deepEqual(ops.find((o) => o.name === "list" && o.namespace === "prompts").query, ["limit", "q"]);
});

test("rendered SDK code encodes path parameters", () => {
  const ops = operations(normalize(spec));
  assert.match(renderTs(ops), /addVersion: \(id: string, body\?: unknown\) => r\.request\("POST", `\/api\/v1\/prompts\/\$\{encodeURIComponent\(id\)\}\/versions`, \{ body \}/);
  assert.match(renderPy(ops), /def add_version\(self, id: str, body: Any = None\) -> Any:/);
  assert.match(renderPy(ops), /f"\/api\/v1\/prompts\/\{quote\(id, safe=''\)\}\/versions"/);
  assert.match(renderPy(ops), /client\.api_keys = _ApiKeys\(client\)/);
});
