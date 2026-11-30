import { describe, expect, it } from "vitest";

import { bestPerMetric, type ConfigSummary, describeConfig, formatDiff, formatMetric, formatP, parseThresholds, presentMetrics } from "@/lib/evaluation";

const cfg = (index: number, metrics: Partial<ConfigSummary["metrics"]>): ConfigSummary => ({
  index, label: `C${index}`, done: 1, errors: 0,
  metrics: metrics as ConfigSummary["metrics"],
  counts: Object.fromEntries(Object.entries(metrics).map(([k, v]) => [k, v === null ? 0 : 1])) as ConfigSummary["counts"],
});

describe("evaluation helpers", () => {
  it("formats metrics by unit", () => {
    expect(formatMetric("ndcg_at_k", 0.12345)).toBe("0.123");
    expect(formatMetric("latency_ms", 850.4)).toBe("850 ms");
    expect(formatMetric("latency_ms", 1520)).toBe("1.5 s");
    expect(formatMetric("tokens", 12345.6)).toBe("12,346");
    expect(formatMetric("cost_usd", 0.0123)).toBe("$0.0123");
    expect(formatMetric("mrr", null)).toBe("–");
    expect(formatDiff("mrr", 0.12)).toBe("+0.120");
    expect(formatDiff("latency_ms", -35)).toBe("−35 ms");
    expect(formatDiff("mrr", null)).toBe("–");
    expect(formatP(0.0004)).toBe("p < 0.001");
    expect(formatP(0.03125)).toBe("p = 0.031");
  });

  it("finds the best configuration per metric, respecting direction", () => {
    const best = bestPerMetric([cfg(0, { mrr: 0.5, latency_ms: 100, faithfulness: null }), cfg(1, { mrr: 0.9, latency_ms: 200, faithfulness: null })]);
    expect(best.mrr).toBe(1);
    expect(best.latency_ms).toBe(0);
    expect(best.faithfulness).toBeUndefined();
    expect(bestPerMetric([cfg(0, { mrr: 1 })])).toEqual({});
    expect(presentMetrics([cfg(0, { mrr: 0.5, faithfulness: null })])).toEqual(["mrr"]);
  });

  it("describes configurations and parses gate thresholds", () => {
    expect(describeConfig({ strategy: "hybrid", k: 4, min_score: 0.2, model: "ollama/x" })).toBe("hybrid · k=4 · min 0.2 · ollama/x");
    expect(describeConfig({ kind: "workflow", workflow_version: 3 })).toBe("Workflow v3");
    expect(parseThresholds("hit_rate >= 0.8\nlatency_ms <= 5000")).toEqual({ thresholds: { hit_rate: 0.8, latency_ms: 5000 } });
    expect(parseThresholds("mrr: 0.5, ndcg_at_k 0.6")).toEqual({ thresholds: { mrr: 0.5, ndcg_at_k: 0.6 } });
    expect(parseThresholds("speed >= 1")).toEqual({ error: "Unknown metric “speed”." });
    expect(parseThresholds("hit rate high")).toHaveProperty("error");
    expect(parseThresholds("  ")).toEqual({ error: "Add at least one threshold." });
  });
});
