import { describe, expect, it } from "vitest";

import { describeGraph, type EntityDetail, radialLayout, relationFrom, relationLabel, type RelationRow } from "@/lib/graph";

const rel = (id: string, s: [string, string], type: string, t: [string, string]): RelationRow => ({
  id, type, source_id: s[0], source_name: s[1], target_id: t[0], target_name: t[1], evidence: [],
});

describe("graph helpers", () => {
  it("labels and orients relations", () => {
    expect(relationLabel("located_in")).toBe("located in");
    const r = rel("r1", ["t", "Data Platform Team"], "owns", ["p", "Project Falcon"]);
    expect(relationFrom("t", r)).toEqual({ outgoing: true, verb: "owns", otherId: "p", otherName: "Project Falcon" });
    expect(relationFrom("p", r)).toMatchObject({ outgoing: false, otherName: "Data Platform Team" });
  });

  it("describes graph stats", () => {
    expect(describeGraph(undefined)).toBe("");
    expect(describeGraph({ graph_model: null, entities: 0, relations: 0, communities: 0, documents: {} }))
      .toBe("The knowledge graph is off for this knowledge base.");
    expect(describeGraph({ graph_model: "ollama/x", entities: 4, relations: 3, communities: 1, documents: { extracted: 2, partial: 1 } }))
      .toBe("4 entities · 3 relations · 1 topic summaries · documents: 1 partial");
  });

  it("lays out neighbours deterministically and merges parallel relations", () => {
    const detail: EntityDetail = {
      id: "t", name: "Team", type: "team", mentions: [],
      relations: [
        rel("r1", ["t", "Team"], "owns", ["p", "Project"]),
        rel("r2", ["m", "Manager"], "manages", ["t", "Team"]),
        rel("r3", ["t", "Team"], "funds", ["p", "Project"]),
      ],
    };
    const placed = radialLayout(detail, 100);
    expect(placed.map((p) => [p.name, p.label])).toEqual([["Manager", "manages"], ["Project", "funds, owns"]]);
    expect(placed[0]).toMatchObject({ x: 0, y: -100 });
    expect(placed[1]).toMatchObject({ x: 0, y: 100 });
    expect(radialLayout({ ...detail, relations: [] }, 100)).toEqual([]);
  });
});
