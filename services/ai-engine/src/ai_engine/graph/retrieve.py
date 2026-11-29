"""Graph retrieval: link entities named in the question, walk their relations (bounded hops), and return
the chunks that mention those entities or state those relations. Every fact returned is tied to the
chunk that states it, so answers built from graph hits cite real passages."""

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from ai_engine.graph.extract import normalize
from ai_engine.graph.neo4j import Neo4jError, Neo4jGraph
from ai_engine.graph.store import GraphStore
from ai_engine.retrieval.fusion import RRF_K
from ai_engine.retrieval.store import Filters

MAX_HOPS = 2
# graph_score by distance from an entity named in the question: a chunk that mentions it (1.0), then chunks
# stating relations one and two hops away. Relations whose type matches a word of the question ("who
# MANAGES the team that OWNS X") score higher, and the walk continues only along them when any match.
# >= GRAPH_EVIDENCE counts as evidence.
MENTION_SCORE = 1.0
MATCHED_SCORES = (0.0, 0.85, 0.7)
UNMATCHED_SCORES = (0.0, 0.6, 0.45)
GRAPH_EVIDENCE = 0.5
STOPWORDS = {
    "in",
    "by",
    "of",
    "to",
    "the",
    "a",
    "an",
    "for",
    "on",
    "at",
    "is",
    "are",
    "was",
    "with",
    "from",
    "and",
}


def stems(text: str) -> set[str]:
    """Crude suffix stripping, enough to match "owns"/"owned"/"owner" and "manages"/"managed"."""
    out = set()
    for w in normalize(text).replace("_", " ").split():
        if w in STOPWORDS:
            continue
        for suffix in ("ing", "ed", "es", "er", "s"):
            if len(w) > len(suffix) + 2 and w.endswith(suffix):
                w = w[: -len(suffix)]
                break
        out.add(w)
    return out


@dataclass
class GraphResult:
    hits: list[dict[str, Any]]
    linked: list[dict[str, Any]] = field(default_factory=list)
    facts: int = 0
    backend: str = "postgres"


def fact_text(rel: dict[str, Any]) -> str:
    return f"{rel['source_name']} —{rel['type']}→ {rel['target_name']}"


class GraphRetriever:
    def __init__(self, store: GraphStore, traversal: Neo4jGraph | None = None) -> None:
        self.store = store
        self.traversal = traversal  # optional Neo4j mirror; PostgreSQL answers when it is absent or fails

    async def _link(self, org: UUID, kb_id: UUID, normalized_query: str) -> tuple[list[dict[str, Any]], str]:
        if self.traversal is not None:
            try:
                return await self.traversal.link(org, kb_id, normalized_query), "neo4j"
            except Neo4jError:
                pass
        return await self.store.link(org, kb_id, normalized_query), "postgres"

    async def _relations(self, org: UUID, kb_id: UUID, ids: list[UUID], backend: str) -> list[dict[str, Any]]:
        if backend == "neo4j" and self.traversal is not None:
            try:
                return await self.traversal.relations_of(org, kb_id, ids)
            except Neo4jError:
                pass
        return await self.store.relations_of(org, kb_id, ids)

    async def search(
        self, org: UUID, kb: dict[str, Any], query: str, k: int, hops: int = 2, filters: Filters | None = None
    ) -> GraphResult:
        hops = max(0, min(MAX_HOPS, hops))
        linked, backend = await self._link(org, kb["id"], normalize(query))
        if not linked:
            return GraphResult([], backend=backend)
        # chunk id -> (best score, facts)
        scored: dict[UUID, tuple[float, list[str]]] = {}

        def add(chunk_id: UUID, score: float, fact: str | None) -> None:
            best, facts = scored.get(chunk_id, (0.0, []))
            if fact and fact not in facts:
                facts = [*facts, fact]
            scored[chunk_id] = (max(best, score), facts)

        seeds = [e["id"] for e in linked]
        question_words = stems(query)
        for entity_id, chunks in (await self.store.mention_chunks(org, seeds)).items():
            name = next(e["name"] for e in linked if e["id"] == entity_id)
            for c in chunks:
                add(c, MENTION_SCORE, f"mentions {name}")
        frontier, seen_entities, seen_relations = set(seeds), set(seeds), set()
        n_facts = 0
        for hop in range(1, hops + 1):
            if not frontier:
                break
            relations = [
                r
                for r in await self._relations(org, kb["id"], list(frontier), backend)
                if r["id"] not in seen_relations
            ]
            matched = [r for r in relations if stems(r["type"]) & question_words]
            nxt: set[UUID] = set()
            for r in relations:
                seen_relations.add(r["id"])
                n_facts += 1
                score = MATCHED_SCORES[hop] if r in matched else UNMATCHED_SCORES[hop]
                for c in r["chunk_ids"]:
                    add(c, score, fact_text(r))
            for r in matched or relations:  # follow the question's relations when it names any
                for end in (r["source_id"], r["target_id"]):
                    if end not in seen_entities:
                        nxt.add(end)
            seen_entities |= nxt
            frontier = nxt
        rows = await self.store.chunks(org, kb["id"], list(scored), filters or Filters())
        hits = []
        for row in rows:
            score, facts = scored[row["id"]]
            hits.append({**row, "graph_score": score, "graph_facts": facts[:6]})
        hits.sort(key=lambda h: (-h["graph_score"], -len(h["graph_facts"]), h["chunk_index"]))
        return GraphResult(hits[: max(k * 2, k)], [dict(e) for e in linked], n_facts, backend)


def fuse_graph(
    text_hits: list[dict[str, Any]], graph_hits: list[dict[str, Any]], graph_weight: float = 1.0
) -> list[dict[str, Any]]:
    """Add graph hits to an already fused vector/keyword list with reciprocal rank fusion."""
    merged: dict[str, dict[str, Any]] = {}
    for h in text_hits:
        merged[str(h["id"])] = {**h, "graph_score": None, "graph_facts": [], "graph_rank": None}
    for rank, g in enumerate(graph_hits, start=1):
        row = merged.get(str(g["id"]))
        if row is None:
            row = merged[str(g["id"])] = {
                **g,
                "vector_rank": None,
                "keyword_rank": None,
                "vector_score": None,
                "keyword_score": None,
                "keyword_coverage": None,
                "fused_score": 0.0,
            }
        row["graph_score"], row["graph_facts"], row["graph_rank"] = g["graph_score"], g["graph_facts"], rank
        row["fused_score"] = float(row.get("fused_score") or 0.0) + graph_weight / (RRF_K + rank)
    return sorted(merged.values(), key=lambda r: -r["fused_score"])
