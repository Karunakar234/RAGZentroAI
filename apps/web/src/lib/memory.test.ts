import { describe, expect, it } from "vitest";

import { describeSettings, groupByKind, type Memory, usage } from "@/lib/memory";

const mem = (over: Partial<Memory>): Memory => ({
  id: "m", kind: "fact", category: "preference", content: "User prefers tea", status: "active", replaces: null,
  source_kind: "message", source_id: null, use_count: 0, last_used_at: null, created_at: "2026-11-01", updated_at: "2026-11-01", ...over,
});

describe("memory helpers", () => {
  it("groups by kind in a fixed order, newest first", () => {
    const groups = groupByKind([mem({ id: "e", kind: "episode" }), mem({ id: "a" }), mem({ id: "b", updated_at: "2026-11-02" })]);
    expect(groups.map(([k, list]) => [k, list.map((m) => m.id)])).toEqual([["fact", ["b", "a"]], ["episode", ["e"]]]);
  });

  it("describes usage and settings", () => {
    expect(usage(mem({}))).toBe("not used yet");
    expect(usage(mem({ use_count: 1 }))).toBe("used 1 time");
    expect(describeSettings({ paused: false, recall: true })).toMatch(/^On:/);
    expect(describeSettings({ paused: true, recall: true })).toMatch(/^Paused/);
    expect(describeSettings({ paused: true, recall: false })).toMatch(/off/);
    expect(describeSettings({ paused: false, recall: false })).toMatch(/not used/);
  });
});
