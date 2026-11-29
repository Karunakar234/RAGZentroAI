"""Reciprocal rank fusion (Cormack et al., 2009): score = Σ weight / (K + rank)."""

from typing import Any

RRF_K = 60


def fuse(
    vector_hits: list[dict[str, Any]],
    keyword_hits: list[dict[str, Any]],
    vector_weight: float,
    keyword_weight: float,
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for rank, hit in enumerate(vector_hits, start=1):
        row = merged.setdefault(
            str(hit["id"]),
            {
                **hit,
                "vector_rank": None,
                "keyword_rank": None,
                "vector_score": None,
                "keyword_score": None,
                "keyword_coverage": None,
                "fused_score": 0.0,
            },
        )
        row["vector_rank"], row["vector_score"] = rank, float(hit["vector_score"])
        row["fused_score"] += vector_weight / (RRF_K + rank)
    for rank, hit in enumerate(keyword_hits, start=1):
        row = merged.setdefault(
            str(hit["id"]),
            {
                **hit,
                "vector_rank": None,
                "keyword_rank": None,
                "vector_score": None,
                "keyword_score": None,
                "keyword_coverage": None,
                "fused_score": 0.0,
            },
        )
        row["keyword_rank"], row["keyword_score"] = rank, float(hit["keyword_score"])
        row["keyword_coverage"] = float(hit["keyword_coverage"])
        row["fused_score"] += keyword_weight / (RRF_K + rank)
    return sorted(
        merged.values(),
        key=lambda r: (-r["fused_score"], r["vector_rank"] or 10**6, r["keyword_rank"] or 10**6),
    )


def fuse_lists(lists: list[list[dict[str, Any]]], limit: int) -> list[dict[str, Any]]:
    """Merge several ranked result lists (one per query and knowledge base) with equal-weight RRF.

    Each list's own order is the input; a chunk found by several queries is boosted. Evidence fields
    keep their best value across lists, and `matched_queries` records which lists found the chunk.
    """
    merged: dict[str, dict[str, Any]] = {}
    for li, hits in enumerate(lists):
        for rank, hit in enumerate(hits, start=1):
            key = str(hit["id"])
            row = merged.get(key)
            if row is None:
                row = merged[key] = {**hit, "multi_score": 0.0, "matched_queries": []}
            else:
                for f in ("vector_score", "keyword_coverage", "keyword_score", "graph_score"):
                    if hit.get(f) is not None and (row.get(f) is None or hit[f] > row[f]):
                        row[f] = hit[f]
                for fact in hit.get("graph_facts") or []:
                    if fact not in row.setdefault("graph_facts", []):
                        row["graph_facts"] = [*row["graph_facts"], fact]
            row["multi_score"] += 1 / (RRF_K + rank)
            # lists may come from several knowledge bases per query: record query indexes, not list indexes
            for qi in hit.get("matched_queries") or [li]:
                if qi not in row["matched_queries"]:
                    row["matched_queries"].append(qi)
            if "per_query" in hit:
                row.setdefault("per_query_merged", {}).update(hit["per_query"])
    for row in merged.values():
        if "per_query_merged" in row:
            row["per_query"] = row.pop("per_query_merged")
    ranked = sorted(merged.values(), key=lambda r: -r["multi_score"])
    for r in ranked:
        r["score"] = round(r["multi_score"], 6)
    return ranked[:limit]
