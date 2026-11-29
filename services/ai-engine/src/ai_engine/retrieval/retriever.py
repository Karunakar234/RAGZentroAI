"""One entry point for every retrieval strategy, used by the search API and by RAG chat."""

import time
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from ai_engine.llm.errors import ProviderError
from ai_engine.llm.service import ModelService
from ai_engine.llm.types import EmbeddingRequest
from ai_engine.retrieval.fusion import fuse
from ai_engine.retrieval.rerank import Reranker, apply_scores
from ai_engine.retrieval.store import Filters, RetrievalStore

Strategy = Literal["vector", "keyword", "hybrid", "hybrid_rerank"]
STRATEGIES: tuple[str, ...] = ("vector", "keyword", "hybrid", "hybrid_rerank")
KEYWORD_EVIDENCE = 0.5  # share of the query's lexemes a chunk must contain to count as evidence


class EmbeddingMismatch(ProviderError):
    code = "embedding_dimension_mismatch"
    retryable = False

    def __init__(self) -> None:
        super().__init__(
            "The embedding model now returns a different vector size. Re-index the knowledge base."
        )


@dataclass
class Params:
    strategy: Strategy
    k: int = 5
    vector_weight: float = 1.0
    keyword_weight: float = 1.0
    rerank_model: str | None = None
    rerank_method: str = "llm"
    rerank_candidates: int = 10
    filters: Filters = field(default_factory=Filters)

    @classmethod
    def for_kb(cls, kb: dict[str, Any], **overrides: Any) -> "Params":
        """Knowledge-base defaults, with any non-None per-request override applied."""
        base: dict[str, Any] = {
            "strategy": kb["retrieval_strategy"],
            "vector_weight": float(kb["vector_weight"]),
            "keyword_weight": float(kb["keyword_weight"]),
            "rerank_model": kb["rerank_model"],
            "rerank_method": kb["rerank_method"],
        }
        base.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**base)


@dataclass
class Result:
    hits: list[dict[str, Any]]
    strategy: str
    timings_ms: dict[str, int]
    rerank_error: str | None = None


def is_evidence(hit: dict[str, Any], min_score: float) -> bool:
    """A chunk counts as evidence if it is semantically close OR shares enough of the query's terms."""
    vs, kc = hit.get("vector_score"), hit.get("keyword_coverage")
    return (vs is not None and vs >= min_score) or (kc is not None and kc >= KEYWORD_EVIDENCE)


class Retriever:
    def __init__(self, store: RetrievalStore, models: ModelService) -> None:
        self.store = store
        self.models = models
        self.reranker = Reranker(models)

    async def _embed(self, org: UUID, kb: dict[str, Any], query: str, cid: str) -> list[float]:
        emb = await self.models.embed(org, EmbeddingRequest(model=kb["embedding_model"], input=[query]), cid)
        vector: list[float] = emb["data"][0]["embedding"]
        if len(vector) != kb["embedding_dimensions"]:
            raise EmbeddingMismatch()
        return vector

    async def search(self, org: UUID, kb: dict[str, Any], query: str, p: Params, cid: str) -> Result:
        timings: dict[str, int] = {}

        def lap(name: str, started: float) -> None:
            timings[name] = int((time.perf_counter() - started) * 1000)

        pool = max(p.k, p.rerank_candidates if p.strategy == "hybrid_rerank" else p.k) * (
            1 if p.strategy in ("vector", "keyword") else 4
        )
        vector_hits: list[dict[str, Any]] = []
        keyword_hits: list[dict[str, Any]] = []
        if (p.strategy != "keyword" and p.vector_weight > 0) or p.strategy == "vector":
            t = time.perf_counter()
            vec = await self._embed(org, kb, query, cid)
            lap("embed", t)
            t = time.perf_counter()
            vector_hits = await self.store.vector(
                org, kb["id"], kb["embedding_dimensions"], vec, pool, p.filters
            )
            lap("vector", t)
        if p.strategy != "vector" and (p.keyword_weight > 0 or p.strategy == "keyword"):
            t = time.perf_counter()
            keyword_hits = await self.store.keyword(
                org, kb["id"], kb["text_search_config"], query, pool, p.filters
            )
            lap("keyword", t)

        if p.strategy == "vector":
            hits = fuse(vector_hits, [], 1.0, 0.0)
        elif p.strategy == "keyword":
            hits = fuse([], keyword_hits, 0.0, 1.0)
        else:
            hits = fuse(vector_hits, keyword_hits, p.vector_weight, p.keyword_weight)
        for h in hits:  # one display score: cosine for vector, rank-fusion score otherwise
            h["score"] = h["vector_score"] if p.strategy == "vector" else h["fused_score"]

        rerank_error = None
        if p.strategy == "hybrid_rerank" and hits:
            head, tail = hits[: p.rerank_candidates], hits[p.rerank_candidates :]
            t = time.perf_counter()
            try:
                if not p.rerank_model:
                    raise ValueError("no rerank model configured")
                scores = await self.reranker.scores(
                    org, p.rerank_method, p.rerank_model, query, [h["content"] for h in head], cid
                )
                head = apply_scores(head, scores)
                for h in head:
                    h["score"] = h["rerank_score"]
            except (ProviderError, ValueError) as exc:
                rerank_error = getattr(exc, "code", None) or str(exc)
            lap("rerank", t)
            hits = head + tail
        return Result(hits=hits[: p.k], strategy=p.strategy, timings_ms=timings, rerank_error=rerank_error)
