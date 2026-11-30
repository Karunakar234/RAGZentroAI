"""Evaluation metrics computed in code (v0.17).

A retrieved passage is relevant when it comes from an expected source (document title, case-insensitive
substring) or contains an expected evidence phrase. Gains are binary. Every metric returns None when it cannot
be computed for a question (for example no labels), and aggregates ignore None.
"""

import math
import random
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from statistics import fmean
from typing import Any

_WORD = re.compile(r"[a-z0-9]+")

# metrics where lower is better (used by comparisons, suggestions and gates)
LOWER_IS_BETTER = frozenset({"latency_ms", "tokens", "cost_usd"})
RETRIEVAL_METRICS = ("recall_at_k", "precision_at_k", "mrr", "ndcg_at_k", "hit_rate")
ANSWER_METRICS = (
    "faithfulness",
    "answer_relevance",
    "answer_f1",
    "citation_correctness",
    "refusal_correct",
)
COST_METRICS = ("latency_ms", "tokens", "cost_usd")
ALL_METRICS = RETRIEVAL_METRICS + ANSWER_METRICS + COST_METRICS


def _norm(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


@dataclass(frozen=True)
class Labels:
    sources: tuple[str, ...] = ()  # expected document titles (or parts of them)
    evidence: tuple[str, ...] = ()  # phrases a relevant passage contains

    @property
    def empty(self) -> bool:
        return not self.sources and not self.evidence

    def matches(self, hit: dict[str, Any]) -> set[str]:
        """The labels this retrieved passage satisfies (empty: not relevant)."""
        found: set[str] = set()
        title = _norm(str(hit.get("title") or ""))
        text = _norm(str(hit.get("excerpt") or hit.get("content") or ""))
        for s in self.sources:
            n = _norm(s)
            if n and n in title:
                found.add("source:" + s)
        for e in self.evidence:
            n = _norm(e)
            if n and n in text:
                found.add("evidence:" + e)
        return found

    def size(self) -> int:
        return len(self.sources) + len(self.evidence)


def relevance(hits: Sequence[dict[str, Any]], labels: Labels) -> list[set[str]]:
    return [labels.matches(h) for h in hits]


def recall_at_k(rel: Sequence[set[str]], labels: Labels, k: int) -> float | None:
    """Share of expected labels covered by the top k passages."""
    if labels.empty:
        return None
    covered: set[str] = set().union(*rel[:k]) if rel[:k] else set()
    return len(covered) / labels.size()


def precision_at_k(rel: Sequence[set[str]], labels: Labels, k: int) -> float | None:
    """Relevant passages among the top k, divided by k (a short list counts missing passages as misses)."""
    if labels.empty or k <= 0:
        return None
    return sum(1 for r in rel[:k] if r) / k


def mrr(rel: Sequence[set[str]], labels: Labels) -> float | None:
    if labels.empty:
        return None
    for i, r in enumerate(rel, start=1):
        if r:
            return 1 / i
    return 0.0


def hit_rate(rel: Sequence[set[str]], labels: Labels, k: int) -> float | None:
    if labels.empty:
        return None
    return 1.0 if any(rel[:k]) else 0.0


def ndcg_at_k(rel: Sequence[set[str]], labels: Labels, k: int) -> float | None:
    """Binary-gain NDCG; the ideal list has min(#labels, k) relevant passages at the top."""
    if labels.empty or k <= 0:
        return None
    dcg = sum(1 / math.log2(i + 1) for i, r in enumerate(rel[:k], start=1) if r)
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(labels.size(), k) + 1))
    return dcg / ideal if ideal else None


def answer_f1(answer: str, expected: str | None) -> float | None:
    """Token-overlap F1 between the answer and the expected answer (SQuAD-style, bag of words)."""
    if not expected:
        return None
    a, e = _norm(answer).split(), _norm(expected).split()
    if not a or not e:
        return 0.0
    counts: dict[str, int] = {}
    for w in e:
        counts[w] = counts.get(w, 0) + 1
    common = 0
    for w in a:
        if counts.get(w, 0) > 0:
            common += 1
            counts[w] -= 1
    if common == 0:
        return 0.0
    p, r = common / len(a), common / len(e)
    return 2 * p * r / (p + r)


def citation_correctness(citations: Sequence[dict[str, Any]], labels: Labels) -> float | None:
    """Share of cited passages that are relevant; None when there are no labels or nothing was cited."""
    if labels.empty or not citations:
        return None
    return sum(1 for c in citations if labels.matches(c)) / len(citations)


def refusal_correct(status: str | None, should_refuse: bool | None) -> float | None:
    """1 when the system declined exactly when it should have (insufficient evidence), else 0."""
    if should_refuse is None:
        return None
    refused = status == "insufficient_evidence"
    return 1.0 if refused == should_refuse else 0.0


# ---------------------------------------------------------------- aggregates and comparisons
def mean(values: Sequence[float | None]) -> float | None:
    xs = [v for v in values if v is not None]
    return fmean(xs) if xs else None


def aggregate(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Mean of every metric over the questions where it is defined, plus how many that was."""
    out: dict[str, Any] = {}
    for m in ALL_METRICS:
        xs = [r.get(m) for r in rows]
        vals = [float(x) for x in xs if isinstance(x, int | float)]
        out[m] = fmean(vals) if vals else None
        out[f"{m}_n"] = len(vals)
    return out


@dataclass(frozen=True)
class Comparison:
    metric: str
    n: int  # paired questions where both configurations have the metric
    baseline: float | None
    candidate: float | None
    diff: float | None  # candidate - baseline
    p_value: float | None  # two-sided paired permutation test
    better: bool | None  # candidate better, taking the metric's direction into account

    def public(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "n": self.n,
            "baseline": self.baseline,
            "candidate": self.candidate,
            "diff": self.diff,
            "p_value": self.p_value,
            "better": self.better,
            "significant": self.p_value is not None and self.p_value < 0.05,
        }


EXACT_LIMIT = 16  # up to 2^16 sign patterns are enumerated exactly; above that, a seeded Monte Carlo test


def permutation_p(diffs: Sequence[float], rounds: int = 20_000, seed: int = 17) -> float | None:
    """Two-sided paired permutation (sign-flip) test of mean difference 0. Deterministic for a given input."""
    d = [x for x in diffs if x != 0]
    if not d:
        return 1.0 if diffs else None
    observed = abs(sum(d))
    eps = 1e-12
    if len(d) <= EXACT_LIMIT:
        total = 1 << len(d)
        extreme = 0
        for mask in range(total):
            s = sum(-x if mask >> i & 1 else x for i, x in enumerate(d))
            if abs(s) >= observed - eps:
                extreme += 1
        return extreme / total
    rng = random.Random(seed)  # noqa: S311  (reproducible test)
    extreme = 0
    for _ in range(rounds):
        s = sum(x if rng.random() < 0.5 else -x for x in d)
        if abs(s) >= observed - eps:
            extreme += 1
    return (extreme + 1) / (rounds + 1)


def compare(
    metric: str,
    baseline: dict[int, float | None],
    candidate: dict[int, float | None],
    test: Callable[[Sequence[float]], float | None] = permutation_p,
) -> Comparison:
    """Compare two configurations on the questions both answered (paired by question index)."""
    pairs = [
        (float(b), float(c))
        for i, b in baseline.items()
        if b is not None and (c := candidate.get(i)) is not None
    ]
    if not pairs:
        return Comparison(metric, 0, None, None, None, None, None)
    b_mean = fmean(p[0] for p in pairs)
    c_mean = fmean(p[1] for p in pairs)
    diff = c_mean - b_mean
    p = test([c - b for b, c in pairs])
    better = None if diff == 0 else (diff < 0 if metric in LOWER_IS_BETTER else diff > 0)
    return Comparison(metric, len(pairs), b_mean, c_mean, diff, p, better)


def gate_failures(summary: dict[str, Any], thresholds: dict[str, float]) -> list[dict[str, Any]]:
    """Thresholds are minimums (maximums for latency, tokens and cost). A missing metric fails."""
    failures = []
    for metric, limit in thresholds.items():
        value = summary.get(metric)
        if value is None:
            failures.append({"metric": metric, "threshold": limit, "value": None})
        elif (value > limit) if metric in LOWER_IS_BETTER else (value < limit):
            failures.append({"metric": metric, "threshold": limit, "value": value})
    return failures
