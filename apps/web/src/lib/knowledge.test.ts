import { describe, expect, it } from "vitest";

import { checkFile, describeStatus, formatBytes, isInFlight } from "@/lib/knowledge";

const base = {
  status: "pending" as const, job_status: null, job_stage: null, job_progress: null, job_attempts: 0,
  job_max_attempts: 3, error_message: null, chunk_count: 0,
};

describe("checkFile", () => {
  it("accepts supported types case-insensitively", () => {
    expect(checkFile({ name: "Report.PDF", size: 10 })).toBeNull();
    expect(checkFile({ name: "notes.md", size: 10 })).toBeNull();
  });
  it("rejects unsupported, empty and oversized files", () => {
    expect(checkFile({ name: "virus.exe", size: 10 })).toMatch(/unsupported/);
    expect(checkFile({ name: "noext", size: 10 })).toMatch(/unsupported/);
    expect(checkFile({ name: "a.txt", size: 0 })).toMatch(/empty/);
    expect(checkFile({ name: "a.pdf", size: 50 * 1_048_576 + 1 })).toMatch(/50 MB/);
  });
});

describe("describeStatus", () => {
  it("describes each pipeline state", () => {
    expect(describeStatus({ ...base, job_status: "queued" })).toBe("Queued");
    expect(describeStatus({ ...base, job_status: "queued", job_attempts: 1 })).toBe("Retrying (attempt 2 of 3)");
    expect(describeStatus({ ...base, job_status: "running", job_stage: "embedding", job_progress: 55 })).toBe("Embedding · 55%");
    expect(describeStatus({ ...base, status: "indexed", job_status: "succeeded", chunk_count: 1 })).toBe("Indexed · 1 chunk");
    expect(describeStatus({ ...base, status: "indexed", job_status: "failed", chunk_count: 4 }))
      .toBe("Indexed · 4 chunks (latest version failed; previous version kept)");
    expect(describeStatus({ ...base, status: "failed", job_status: "failed", error_message: "The PDF is encrypted." }))
      .toBe("The PDF is encrypted.");
  });
  it("knows which jobs are in flight", () => {
    expect(isInFlight({ job_status: "running" })).toBe(true);
    expect(isInFlight({ job_status: "succeeded" })).toBe(false);
  });
});

describe("formatBytes", () => {
  it("formats sizes", () => {
    expect(formatBytes(null)).toBe("—");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatBytes(3 * 1_048_576)).toBe("3.0 MB");
  });
});

describe("search helpers", () => {
  it("summarizes why a hit matched", async () => {
    const { matchSummary } = await import("@/lib/knowledge");
    const hit = { id: "1", chunk_index: 0, content: "", page_number: null, metadata: {}, document_id: "d", title: "t", score: 0.03,
      vector_score: 0.71, keyword_score: 0.2, keyword_coverage: 0.5, vector_rank: 2, keyword_rank: 1, rerank_score: 0.9 };
    expect(matchSummary(hit)).toBe("semantic #2 (0.71) · keyword #1 (50% of terms) · rerank 0.90");
    expect(matchSummary({ ...hit, vector_rank: null, rerank_score: null })).toBe("keyword #1 (50% of terms)");
  });
  it("drops empty filters", async () => {
    const { cleanFilters } = await import("@/lib/knowledge");
    expect(cleanFilters({ document_ids: [], heading: "  ", mime_types: ["application/pdf"] })).toEqual({ mime_types: ["application/pdf"] });
  });
});

describe("multimodal helpers (v0.10)", () => {
  it("summarizes what the media stage did", async () => {
    const { describeMedia } = await import("@/lib/knowledge");
    expect(describeMedia(undefined)).toBe("");
    expect(describeMedia({ ocr_pages: 0, images: 0, tables: 0, errors: 0 })).toBe("");
    expect(describeMedia({ ocr_pages: 2, tables: 1, images: 3, ocr_images: 1, described: 2, skipped_images: 1, errors: 1 }))
      .toBe("2 scanned pages read by OCR · 1 table · 3 images (1 with text, 2 described) · 1 image skipped · 1 problem while reading images");
    expect(describeMedia({ ocr_unavailable: true })).toBe("OCR is not installed on the server");
  });

  it("parses table chunks and accepts images for upload", async () => {
    const { parseTable, checkFile } = await import("@/lib/knowledge");
    expect(parseTable("| Item | Price |\n| --- | --- |\n| Widget | 12.50 |")).toEqual([["Item", "Price"], ["Widget", "12.50"]]);
    expect(parseTable("not a table")).toEqual([]);
    expect(checkFile({ name: "scan.PNG", size: 10 })).toBeNull();
    expect(checkFile({ name: "photo.jpeg", size: 10 })).toBeNull();
    expect(checkFile({ name: "vector.svg", size: 10 })).toContain("unsupported type");
  });
});
