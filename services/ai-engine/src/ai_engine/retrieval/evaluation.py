"""Retrieval metrics for a labelled question set (Recall@k and MRR)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Metrics:
    n: int
    recall_at_1: float
    recall_at_3: float
    recall_at_5: float
    mrr: float  # mean reciprocal rank of the first relevant hit (0 when none was retrieved)

    def row(self) -> str:
        return (
            f"R@1 {self.recall_at_1:.2f} | R@3 {self.recall_at_3:.2f} | R@5 {self.recall_at_5:.2f} | "
            f"MRR {self.mrr:.3f} | n={self.n}"
        )


def first_relevant_rank(hits: Sequence[str], is_relevant: Callable[[str], bool]) -> int | None:
    for i, hit in enumerate(hits, start=1):
        if is_relevant(hit):
            return i
    return None


def metrics(ranks: Sequence[int | None]) -> Metrics:
    n = len(ranks)
    if n == 0:
        return Metrics(0, 0.0, 0.0, 0.0, 0.0)

    def recall(k: int) -> float:
        return sum(1 for r in ranks if r is not None and r <= k) / n

    return Metrics(n, recall(1), recall(3), recall(5), sum(1 / r for r in ranks if r) / n)
