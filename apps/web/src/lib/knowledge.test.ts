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
