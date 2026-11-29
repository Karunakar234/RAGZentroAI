import { describe, expect, it } from "vitest";

import { citationLabel, segmentAnswer, type StoredMessage, turnsFromMessages } from "@/lib/rag";

describe("segmentAnswer", () => {
  it("splits text and citation markers", () => {
    expect(segmentAnswer("Refunds take 30 days [S1]. Shipping [S2, s3][S4].")).toEqual([
      { kind: "text", text: "Refunds take 30 days " },
      { kind: "cite", id: "S1" },
      { kind: "text", text: ". Shipping " },
      { kind: "cite", id: "S2" }, { kind: "cite", id: "S3" }, { kind: "cite", id: "S4" },
      { kind: "text", text: "." },
    ]);
  });
  it("leaves text without markers alone", () => {
    expect(segmentAnswer("plain [1] text")).toEqual([{ kind: "text", text: "plain [1] text" }]);
  });
});

describe("turnsFromMessages", () => {
  const msg = (over: Partial<StoredMessage>): StoredMessage => ({
    id: "m", role: "user", content: "", standalone_query: null, citations: [], status: "complete", model: null,
    error_code: null, created_at: "2026-11-28T00:00:00Z", ...over,
  });
  it("pairs questions with answers and keeps statuses", () => {
    const turns = turnsFromMessages([
      msg({ id: "1", role: "user", content: "q1" }),
      msg({ id: "2", role: "assistant", content: "a1 [S1]", model: "ollama/x" }),
      msg({ id: "3", role: "user", content: "q2" }),
      msg({ id: "4", role: "assistant", content: "", status: "error" }),
    ]);
    expect(turns.map((t) => [t.question, t.answer, t.status])).toEqual([["q1", "a1 [S1]", "complete"], ["q2", "", "error"]]);
    expect(turns[1].error).toBeTruthy();
  });
});

it("labels citations with page and section", () => {
  expect(citationLabel({ title: "guide.pdf", page: 4, headings: ["Billing", "Refunds"] })).toBe("guide.pdf · p. 4 · Billing › Refunds");
  expect(citationLabel({ title: "notes.txt", page: null, headings: [] })).toBe("notes.txt");
});

describe("describePlan", () => {
  it("summarizes router decisions", async () => {
    const { describePlan } = await import("@/lib/rag");
    const base = { queries: ["q"], sub_questions: [], strategy: null, keyword_weight: null, reason: "", source: "rules" };
    expect(describePlan({ ...base, intent: "lookup", mode: "single" })).toBe("Lookup");
    expect(describePlan({ ...base, intent: "multi_part", mode: "decompose", queries: ["q", "a", "b"], sub_questions: ["a", "b"], source: "model" }))
      .toBe("Multi-part question · split into 2 sub-questions · planned by the model");
    expect(describePlan({ ...base, intent: "lookup", mode: "multi_query", queries: ["q", "r1", "r2"], keyword_weight: 2, source: "rules (model output unusable)" }))
      .toBe("Lookup · 2 rephrasings · keyword-weighted · rules (model plan unusable)");
  });
  it("prefixes the knowledge base in multi-knowledge-base citations", async () => {
    const { citationLabel } = await import("@/lib/rag");
    expect(citationLabel({ title: "a.md", page: null, headings: [], knowledge_base_name: "HR" })).toBe("HR / a.md");
  });
});
