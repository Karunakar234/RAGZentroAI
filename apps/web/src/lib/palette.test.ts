import { describe, expect, it } from "vitest";

import { move, type PaletteItem, rank, score } from "@/lib/palette";

const items: PaletteItem[] = [
  { id: "p1", group: "Pages", label: "Agent Runs", href: "/agents" },
  { id: "p2", group: "Pages", label: "Multi-Agent Workspace", href: "/multi-agent" },
  { id: "a1", group: "Actions", label: "Toggle theme", action: "toggle-theme", keywords: ["dark", "light"] },
  { id: "k1", group: "Knowledge bases", label: "Store policies" },
  { id: "d1", group: "Documents", label: "policies.md", hint: "Store policies" },
  { id: "c1", group: "Conversations", label: "Refund window" },
];

describe("score", () => {
  it("ranks prefix over word start over substring over hint", () => {
    expect(score(items[0], "agent")).toBeGreaterThan(score(items[1], "agent"));
    expect(score(items[1], "agent")).toBeGreaterThan(score({ id: "x", group: "Pages", label: "Reagents" }, "agent"));
    expect(score(items[4], "store")).toBeGreaterThan(0); // via hint
    expect(score(items[2], "dark")).toBeGreaterThan(0); // via keyword
    expect(score(items[0], "agent zzz")).toBe(0); // every word must match
    expect(score(items[0], "AGÉNT")).toBeGreaterThan(0); // case and accents ignored
    expect(score(items[0], "(")).toBe(0); // regex characters are literal
  });
});

describe("rank", () => {
  it("groups results in a fixed order", () => {
    expect(rank(items, "polic").map((i) => i.id)).toEqual(["k1", "d1"]);
    expect(rank(items, "").map((i) => i.group)[0]).toBe("Actions");
  });

  it("caps each group", () => {
    const many = Array.from({ length: 20 }, (_, i): PaletteItem => ({ id: `c${i}`, group: "Conversations", label: `Chat ${i}` }));
    expect(rank(many, "chat")).toHaveLength(6);
    expect(rank(many, "")).toHaveLength(3);
  });
});

describe("move", () => {
  it("wraps", () => {
    expect(move(0, -1, 3)).toBe(2);
    expect(move(2, 1, 3)).toBe(0);
    expect(move(0, 1, 0)).toBe(0);
  });
});
