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
