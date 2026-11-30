"""Summaries, comparisons, suggestions and gate verdicts for experiments (v0.17). Pure functions over stored
results, so a partial experiment can be summarized too."""

from typing import Any

from ai_engine.evaluation.metrics import ALL_METRICS, aggregate, compare, gate_failures

# the metric a suggestion optimizes: the first one every configuration has values for
PRIMARY_ORDER = ("ndcg_at_k", "faithfulness", "answer_f1", "refusal_correct", "answer_relevance")


def by_config(results: list[dict[str, Any]], n_configs: int) -> list[dict[int, dict[str, Any]]]:
    out: list[dict[int, dict[str, Any]]] = [{} for _ in range(n_configs)]
    for r in results:
        i = int(r["config_index"])
        if 0 <= i < n_configs:
            metrics = dict(r.get("metrics") or {})
            metrics["_status"] = r.get("status")
            out[i][int(r["case_index"])] = metrics
    return out


def promotable(config: dict[str, Any]) -> dict[str, Any] | None:
    """The knowledge-base settings an approved promotion of this configuration writes, or None."""
    if config.get("kind", "rag") != "rag" or not config.get("knowledge_base_id"):
        return None
    settings: dict[str, Any] = {
        "answer_defaults": {"k": int(config.get("k", 5)), "min_score": float(config.get("min_score", 0.25))}
    }
    if config.get("strategy"):
        settings["retrieval"] = {"retrieval_strategy": config["strategy"]}
    return settings


def summarize(
    configs: list[dict[str, Any]],
    results: list[dict[str, Any]],
    n_cases: int,
    thresholds: dict[str, float] | None = None,
    default_kb: str | None = None,
) -> dict[str, Any]:
    """`default_kb`: the dataset's knowledge base, used by configurations that do not name one."""
    if default_kb:
        configs = [
            c if c.get("knowledge_base_id") else {**c, "knowledge_base_id": default_kb} for c in configs
        ]
    grouped = by_config(results, len(configs))
    per_config: list[dict[str, Any]] = []
    for i, rows in enumerate(grouped):
        agg = aggregate(list(rows.values()))
        per_config.append(
            {
                "index": i,
                "label": configs[i].get("label") or f"Config {i + 1}",
                "done": len(rows),
                "errors": sum(1 for r in rows.values() if r.get("_status") == "error"),
                "metrics": {m: agg[m] for m in ALL_METRICS},
                "counts": {m: agg[f"{m}_n"] for m in ALL_METRICS},
            }
        )
    comparisons = []
    for i in range(1, len(configs)):
        for m in ALL_METRICS:
            c = compare(
                m,
                {k: v.get(m) for k, v in grouped[0].items()},
                {k: v.get(m) for k, v in grouped[i].items()},
            )
            if c.n:
                comparisons.append({"config_index": i} | c.public())
    summary: dict[str, Any] = {
        "cases": n_cases,
        "total": n_cases * len(configs),
        "done": len(results),
        "configs": per_config,
        "comparisons": comparisons,
        "suggestion": suggest(configs, per_config, comparisons),
    }
    if thresholds is not None and per_config:
        baseline: dict[str, Any] = per_config[0]["metrics"]
        failures = gate_failures(baseline, thresholds)
        summary["gate"] = {"passed": not failures, "failures": failures, "thresholds": thresholds}
    return summary


def suggest(
    configs: list[dict[str, Any]], per_config: list[dict[str, Any]], comparisons: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if len(per_config) < 2:
        return None
    primary = next(
        (m for m in PRIMARY_ORDER if all(c["counts"].get(m) for c in per_config)),
        None,
    )
    if primary is None:
        return None

    def key(c: dict[str, Any]) -> tuple[float, float, float]:
        m = c["metrics"]
        return (-(m[primary] or 0.0), m.get("cost_usd") or 0.0, m.get("latency_ms") or 0.0)

    best = min(per_config, key=key)
    i = best["index"]
    vs = next(
        (c for c in comparisons if c["config_index"] == i and c["metric"] == primary),
        None,
    )
    significant = bool(vs and vs["significant"] and vs["better"])
    base_value = per_config[0]["metrics"][primary]
    if i != 0 and base_value is not None and best["metrics"][primary] == base_value:
        reason = (
            f"{best['label']} ties the baseline on {primary} and is cheaper or faster; "
            "the quality difference is zero on this dataset."
        )
    elif i == 0:
        reason = f"The baseline is best on {primary}; keep the current configuration."
    elif significant:
        reason = f"{best['label']} is better than the baseline on {primary} (p < 0.05)."
    else:
        reason = (
            f"{best['label']} has the best {primary}, but the difference to the baseline is not "
            "statistically significant on this dataset; consider more questions before promoting it."
        )
    settings = promotable(configs[i]) if i != 0 else None
    return {
        "config_index": i,
        "metric": primary,
        "value": best["metrics"][primary],
        "significant": significant,
        "reason": reason,
        "promotable": settings is not None,
        "settings": settings,
    }
