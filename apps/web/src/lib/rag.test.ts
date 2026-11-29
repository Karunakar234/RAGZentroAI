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

describe("corrective summaries", () => {
  it("describes grading, retries, coverage and web use", async () => {
    const { describeCorrective } = await import("@/lib/rag");
    expect(describeCorrective({ mode: "auto", attempts: [], dropped: [], uncovered: [], web: null, model_calls: 0 })).toBeNull();
    expect(describeCorrective({ mode: "auto", attempts: [{ attempt: 1, queries: ["q"], found: 2 }], uncovered: ["parking"],
      dropped: [{ title: "a", chunk_index: 0, reason: "r" }], web: { used: true, results: 1 }, model_calls: 2 }))
      .toBe("1 irrelevant passage dropped · retry 1 found 2 passages · not covered: parking · 1 web result used");
  });
  it("describes verification", async () => {
    const { describeVerification } = await import("@/lib/rag");
    expect(describeVerification({ method: "lexical", checked: 2, supported: 2, unsupported: [], claims: [] })).toBe("All 2 cited statements matched their sources");
    expect(describeVerification({ method: "lexical", checked: 2, supported: 1, claims: [],
      unsupported: [{ sentence: "x", sources: ["S1"], support: 0.1, verdict: "unsupported", by: "lexical" }] }))
      .toBe("1 statement not clearly supported by the cited sources");
  });
  it("segments web citations", async () => {
    const { segmentAnswer } = await import("@/lib/rag");
    expect(segmentAnswer("Leonardo [W1].")).toEqual([{ kind: "text", text: "Leonardo " }, { kind: "cite", id: "W1" }, { kind: "text", text: "." }]);
  });
});
