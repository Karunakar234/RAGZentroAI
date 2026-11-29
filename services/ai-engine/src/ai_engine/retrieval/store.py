"""SQL for candidate generation. Every query is tenant-scoped (RLS) and restricted to one knowledge
base; metadata filters are applied in SQL, never after the fact."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from ai_engine.db import Database
from ai_engine.ingestion.store import SUPPORTED_DIMENSIONS, vector_literal

SEARCH_CONFIGS = (
    "simple",
    "english",
    "spanish",
    "french",
    "german",
    "italian",
    "portuguese",
    "dutch",
    "russian",
)

HIT_COLUMNS = """c.id, c.chunk_index, c.content, c.page_number, c.metadata, c.document_version,
    d.id AS document_id, d.title, d.mime_type, d.created_at AS document_created_at, d.source_uri"""


@dataclass
class Filters:
    document_ids: list[UUID] = field(default_factory=list)
    mime_types: list[str] = field(default_factory=list)
    created_after: datetime | None = None
    created_before: datetime | None = None
    heading: str | None = None  # case-insensitive substring of any heading on the chunk's path

    def active(self) -> bool:
        return bool(
            self.document_ids or self.mime_types or self.created_after or self.created_before or self.heading
        )

    def sql(self) -> tuple[str, list[Any]]:
        parts: list[str] = []
        params: list[Any] = []
        if self.document_ids:
            parts.append("c.document_id = ANY(%s)")
            params.append(self.document_ids)
        if self.mime_types:
            parts.append("d.mime_type = ANY(%s)")
            params.append(self.mime_types)
        if self.created_after:
            parts.append("d.created_at >= %s")
            params.append(self.created_after)
        if self.created_before:
            parts.append("d.created_at < %s")
            params.append(self.created_before)
        if self.heading:
            escaped = self.heading.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            parts.append(
                "EXISTS (SELECT 1 FROM jsonb_array_elements_text(c.metadata -> 'headings') h "
                "WHERE h ILIKE %s)"
            )
            params.append(f"%{escaped}%")
        return "".join(f" AND {p}" for p in parts), params


class RetrievalStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def vector(
        self, org: UUID, kb_id: UUID, dim: int, query_vector: list[float], limit: int, filters: Filters
    ) -> list[dict[str, Any]]:
        if dim not in SUPPORTED_DIMENSIONS:  # interpolated below, so it must be one of these integers
            raise ValueError("unsupported dimension")
        where, params = filters.sql()
        vec = vector_literal(query_vector)
        sql = f"""
            SELECT {HIT_COLUMNS}, 1 - (c.embedding::vector({dim}) <=> %s::vector({dim})) AS vector_score
            FROM document_chunks c JOIN documents d ON d.id = c.document_id
            WHERE c.knowledge_base_id = %s AND c.embedding_dim = {dim}{where}
            ORDER BY c.embedding::vector({dim}) <=> %s::vector({dim})
            LIMIT %s"""  # noqa: S608 - only a whitelisted integer and fixed fragments are interpolated
        async with self.db.tenant(org) as conn:
            # The HNSW index is shared by every tenant and knowledge base with this dimension, and
            # pgvector applies the tenant/KB/metadata conditions AFTER the graph walk. A walk of the
            # default 40 candidates can therefore return fewer than `limit` rows (measured: 17 of 20
            # with two equal-sized knowledge bases). Widen it: more with metadata filters.
            ef = 400 if filters.active() else min(1000, max(100, limit * 10))
            await conn.execute(f"SET LOCAL hnsw.ef_search = {int(ef)}")
            cur = await conn.execute(sql, (vec, kb_id, *params, vec, limit))
            return list(await cur.fetchall())

    async def keyword(
        self, org: UUID, kb_id: UUID, config: str, text: str, limit: int, filters: Filters
    ) -> list[dict[str, Any]]:
        """OR-match of the query's lexemes (natural questions rarely contain every term), ranked by
        ts_rank_cd with headings weighted above body text. `keyword_coverage` is the share of the
        query's lexemes that the chunk contains; the RAG evidence gate uses it."""
        if config not in SEARCH_CONFIGS:
            raise ValueError("unsupported text search configuration")
        where, params = filters.sql()
        sql = f"""
            WITH q AS (
                SELECT ARRAY(SELECT DISTINCT l FROM unnest(tsvector_to_array(to_tsvector(%s::regconfig, %s))) l
                             WHERE l !~ '[''\\\\]') AS lex),  -- quotes/backslashes cannot be quoted safely in tsquery
            t AS (SELECT lex, array_to_string(ARRAY(SELECT quote_literal(l) FROM unnest(lex) l), ' | ')::tsquery AS tsq
                  FROM q WHERE cardinality(lex) > 0)
            SELECT {HIT_COLUMNS}, ts_rank_cd(c.search_tsv, t.tsq, 1) AS keyword_score,
                   (SELECT count(*) FROM unnest(t.lex) l WHERE c.search_tsv @@ quote_literal(l)::tsquery)::float
                     / cardinality(t.lex) AS keyword_coverage
            FROM t, document_chunks c JOIN documents d ON d.id = c.document_id
            WHERE c.knowledge_base_id = %s AND c.search_tsv @@ t.tsq{where}
            ORDER BY keyword_score DESC, c.chunk_index
            LIMIT %s"""  # noqa: S608 - fixed fragments only
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(sql, (config, text[:2000], kb_id, *params, limit))
            return list(await cur.fetchall())
