import { describe, expect, it } from "vitest";

import {
  addNode, connect, disconnect, formatMap, type Graph, isActive, moveNode, newNodeId, parseMap, preview, problemsByNode, reaches,
  removeNode, setConfig,
} from "@/lib/workflows";

const base: Graph = {
  nodes: [
    { id: "start", type: "trigger", config: {}, position: { x: 0, y: 0 } },
    { id: "check", type: "condition", config: { expression: "true" }, position: { x: 0, y: 120 } },
    { id: "out", type: "output", config: { value: "1" }, position: { x: 0, y: 240 } },
  ],
  edges: [{ source: "start", target: "check", handle: "out" }],
};

describe("graph editing", () => {
  it("adds nodes with unique ids below the others", () => {
    const g = addNode(addNode(base, "answer"), "answer");
    expect(g.nodes.slice(-2).map((n) => n.id)).toEqual(["answer1", "answer2"]);
    expect(g.nodes.at(-2)!.position.y).toBe(360);
    expect(newNodeId(base, "multi_agent")).toBe("multiagent1");
  });

  it("connects only through real handles and never into a cycle", () => {
    const ok = connect(base, "check", "true", "out");
    expect(typeof ok).toBe("object");
    const g = ok as Graph;
    expect(connect(g, "check", "true", "out")).toMatch(/already exists/);
    expect(connect(g, "check", "out", "out")).toMatch(/no “out” output/);
    expect(connect(g, "out", "out", "start")).toMatch(/no “out” output|trigger/);
    expect(connect(g, "check", "false", "check")).toMatch(/itself/);
    expect(connect(g, "check", "false", "start")).toMatch(/trigger/);
    const loop = connect({ ...g, nodes: [...g.nodes, { id: "t", type: "transform", config: {}, position: { x: 0, y: 0 } }] }, "check", "false", "t") as Graph;
    expect(connect(loop, "t", "out", "check")).toMatch(/cycle/);
    expect(reaches(loop, "start", "t")).toBe(true);
    expect(disconnect(g, { source: "check", target: "out", handle: "true" }).edges).toHaveLength(1);
  });

  it("removes a node with its connections, edits config and positions", () => {
    expect(removeNode(base, "check").edges).toEqual([]);
    const g = setConfig(setConfig(base, "out", "value", "2"), "check", "expression", "");
    expect(g.nodes[2].config).toEqual({ value: "2" });
    expect(g.nodes[1].config).toEqual({});
    expect(moveNode(base, "out", { x: 10.6, y: 3.2 }).nodes[2].position).toEqual({ x: 11, y: 3 });
  });
});

describe("helpers", () => {
  it("parses and formats name = value maps", () => {
    expect(parseMap("a = {{ input.x }}\n= bad\nb=2\n\nnoequals")).toEqual({ a: "{{ input.x }}", b: "2" });
    expect(formatMap({ a: "1", b: "x = y" })).toBe("a = 1\nb = x = y");
    expect(formatMap(null)).toBe("");
  });
  it("groups problems by node and previews outputs", () => {
    const m = problemsByNode([{ node: "a", message: "x" }, { node: null, message: "y" }, { node: "a", message: "z" }]);
    expect(m.get("a")).toEqual(["x", "z"]);
    expect(preview({ a: "x".repeat(300) }, 20)).toHaveLength(21);
    expect(preview(null)).toBe("");
    expect(isActive("awaiting_approval")).toBe(true);
    expect(isActive("succeeded")).toBe(false);
  });
});
