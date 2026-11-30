import { describe, expect, it } from "vitest";

import type { SearchHit } from "@/lib/knowledge";
import {
  curlExample, groupByTag, type OpenApiDoc, operations, overlap, relativeTime, renderPreview, templateProblem, templateVariables,
} from "@/lib/workspace";

describe("prompt templates", () => {
  it("finds variables like the server", () => {
    expect(templateVariables("Compare {{a}} with {{ b }} and {{a}}")).toEqual(["a", "b"]);
    expect(templateVariables("{{1x}} {{a.b}}")).toEqual([]);
  });
  it("previews only filled values", () => {
    expect(renderPreview("Hi {{name}}, {{day}}", { name: "Ana", day: " " })).toBe("Hi Ana, {{day}}");
  });
  it("reports problems", () => {
    expect(templateProblem("ok {{x}}")).toBeNull();
    expect(templateProblem("  ")).toMatch(/empty/);
    expect(templateProblem("bad {{ x")).toMatch(/Unbalanced/);
    expect(templateProblem("x".repeat(8001))).toMatch(/8,000/);
    expect(templateProblem(Array.from({ length: 21 }, (_, i) => `{{v${i}}}`).join(" "))).toMatch(/20 variables/);
  });
});

describe("relativeTime", () => {
  const now = new Date("2026-11-30T12:00:00Z");
  it("formats past and future", () => {
    expect(relativeTime(null, now)).toBe("never");
    expect(relativeTime("2026-11-30T11:59:30Z", now)).toBe("30 seconds ago");
    expect(relativeTime("2026-11-30T10:00:00Z", now)).toBe("2 hours ago");
    expect(relativeTime("2026-12-30T12:00:00Z", now)).toBe("in 30 days");
    expect(relativeTime("2026-11-30T11:59:00Z", now)).toBe("1 minute ago");
  });
});

describe("OpenAPI", () => {
  const doc: OpenApiDoc = { paths: {
    "/api/v1/prompts": { get: { tags: ["Prompts"], summary: "List", parameters: [{ name: "q", in: "query" }] }, post: { tags: ["Prompts"], summary: "Create" } },
    "/api/v1/health": { get: { summary: "Health" } },
  } };
  it("lists operations grouped by tag", () => {
    const ops = operations(doc);
    expect(ops.map((o) => `${o.method} ${o.path}`)).toEqual(["GET /api/v1/health", "GET /api/v1/prompts", "POST /api/v1/prompts"]);
    expect(ops[1].params).toEqual(["q"]);
    expect(groupByTag(ops).map(([t, o]) => [t, o.length])).toEqual([["Other", 1], ["Prompts", 2]]);
  });
  it("builds curl with the key as a variable", () => {
    const post = operations(doc)[2];
    expect(curlExample(post)).toContain(`-H "Authorization: Bearer $RAGZ_API_KEY"`);
    expect(curlExample(post)).toContain("-d '{}'");
    expect(curlExample(operations(doc)[0])).not.toContain("-d");
  });
});

describe("overlap", () => {
  const h = (id: string) => ({ id }) as SearchHit;
  it("compares result sets", () => {
    expect(overlap([h("a"), h("b")], [h("b"), h("c")])).toBe(0.5);
    expect(overlap([], [])).toBe(1);
    expect(overlap([h("a")], [])).toBe(0);
  });
});
