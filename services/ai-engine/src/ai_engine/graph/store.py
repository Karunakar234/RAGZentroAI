"""Knowledge-graph persistence (V9). Tenant-scoped like everything else: every method runs under
`Database.tenant(org)`, and facts are written in the same transaction as the chunks they come from."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import DictRow

from ai_engine.db import Database
from ai_engine.graph.extract import ChunkFacts
from ai_engine.retrieval.store import HIT_COLUMNS, Filters

MAX_LINKED = 10
MAX_RELATIONS_PER_HOP = 50


async def save_facts(
    conn: AsyncConnection[DictRow],
    org: UUID,
    kb_id: UUID,
    document_id: UUID,
    chunk_facts: Sequence[tuple[UUID, ChunkFacts]],
) -> int:
    """Upsert entities and relations and link them to their chunks. Returns facts written."""
    written = 0
    for chunk_id, facts in chunk_facts:
        ids: dict[str, UUID] = {}
        for e in facts.entities:
            cur = await conn.execute(
                """INSERT INTO kg_entities (organization_id, knowledge_base_id, name, normalized, type)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (knowledge_base_id, normalized, type) DO UPDATE SET normalized =
                       EXCLUDED.normalized
                   RETURNING id""",
                (org, kb_id, e.name, e.normalized, e.type),
            )
            row = await cur.fetchone()
            assert row is not None
            ids[e.normalized] = row["id"]
            await conn.execute(
                """INSERT INTO kg_mentions (organization_id, knowledge_base_id, entity_id, chunk_id,
                    document_id,
                     description) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (org, kb_id, row["id"], chunk_id, document_id, e.description[:500] or None),
            )
            written += 1
        for r in facts.relations:
            cur = await conn.execute(
                """INSERT INTO kg_relations (organization_id, knowledge_base_id, source_id, target_id, type)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (knowledge_base_id, source_id, target_id, type) DO UPDATE SET type =
                       EXCLUDED.type
                   RETURNING id""",
                (org, kb_id, ids[r.source], ids[r.target], r.type),
            )
            row = await cur.fetchone()
            assert row is not None
            await conn.execute(
                """INSERT INTO kg_relation_evidence (organization_id, knowledge_base_id, relation_id,
                    chunk_id,
                     document_id, description) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (org, kb_id, row["id"], chunk_id, document_id, r.description[:500] or None),
            )
            written += 1
    return written


async def prune(conn: AsyncConnection[DictRow], kb_id: UUID) -> int:
    """Remove facts no chunk supports any more (after chunks were replaced or deleted). Relations go
    first; entities without mentions follow (their remaining relations cascade)."""
    cur = await conn.execute(
        """DELETE FROM kg_relations r WHERE r.knowledge_base_id = %s
           AND NOT EXISTS (SELECT 1 FROM kg_relation_evidence e WHERE e.relation_id = r.id)""",
        (kb_id,),
    )
    removed = cur.rowcount
    cur = await conn.execute(
        """DELETE FROM kg_entities e WHERE e.knowledge_base_id = %s
           AND NOT EXISTS (SELECT 1 FROM kg_mentions m WHERE m.entity_id = e.id)""",
        (kb_id,),
    )
    return removed + cur.rowcount


async def drop_communities(conn: AsyncConnection[DictRow], kb_id: UUID) -> None:
    await conn.execute("DELETE FROM kg_communities WHERE knowledge_base_id = %s", (kb_id,))


async def clear(conn: AsyncConnection[DictRow], kb_id: UUID) -> None:
    """Remove the whole graph of a knowledge base (graph extraction switched off)."""
    await conn.execute("DELETE FROM kg_entities WHERE knowledge_base_id = %s", (kb_id,))
    await drop_communities(conn, kb_id)
    await conn.execute(
        "UPDATE documents SET graph_status = 'off', graph_chunks_failed = 0 WHERE knowledge_base_id = %s",
        (kb_id,),
    )


class GraphStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------------ browsing
    async def stats(self, org: UUID, kb_id: UUID) -> dict[str, Any]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT (SELECT count(*) FROM kg_entities WHERE knowledge_base_id = %(kb)s) AS entities,
                          (SELECT count(*) FROM kg_relations WHERE knowledge_base_id = %(kb)s) AS relations,
                          (SELECT count(*) FROM kg_communities WHERE knowledge_base_id = %(kb)s) AS
                              communities""",
                {"kb": kb_id},
            )
            row = await cur.fetchone()
            cur = await conn.execute(
                "SELECT graph_status, count(*) AS n FROM documents WHERE knowledge_base_id = %s GROUP BY 1",
                (kb_id,),
            )
            docs = {r["graph_status"]: r["n"] for r in await cur.fetchall()}
            return {**(row or {}), "documents": docs}

    async def entities(self, org: UUID, kb_id: UUID, query: str | None, limit: int) -> list[dict[str, Any]]:
        where, params = "", []
        if query:
            escaped = query.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where, params = " AND e.normalized LIKE %s", [f"%{escaped}%"]
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT e.id, e.name, e.type,
                       (SELECT count(*) FROM kg_mentions m WHERE m.entity_id = e.id) AS mentions,
                       (SELECT count(*) FROM kg_relations r WHERE r.source_id = e.id OR r.target_id =
                           e.id) AS degree
                    FROM kg_entities e WHERE e.knowledge_base_id = %s{where}
                    ORDER BY degree DESC, mentions DESC, e.name LIMIT %s""",  # noqa: S608 - fixed fragment
                (kb_id, *params, limit),
            )
            return list(await cur.fetchall())

    async def entity(self, org: UUID, kb_id: UUID, entity_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT id, name, type FROM kg_entities WHERE id = %s AND knowledge_base_id = %s",
                (entity_id, kb_id),
            )
            entity = await cur.fetchone()
            if entity is None:
                return None
            cur = await conn.execute(
                """SELECT r.id, r.type, r.source_id, s.name AS source_name, r.target_id, t.name AS
                    target_name,
                          (SELECT json_agg(json_build_object('chunk_id', ev.chunk_id, 'document_id',
                              ev.document_id,
                                   'description', ev.description)) FROM kg_relation_evidence ev
                           WHERE ev.relation_id = r.id) AS evidence
                   FROM kg_relations r JOIN kg_entities s ON s.id = r.source_id JOIN kg_entities t ON
                       t.id = r.target_id
                   WHERE r.source_id = %s OR r.target_id = %s ORDER BY r.type LIMIT 200""",
                (entity_id, entity_id),
            )
            entity["relations"] = list(await cur.fetchall())
            cur = await conn.execute(
                """SELECT m.chunk_id, m.document_id, d.title, c.chunk_index, c.page_number, m.description,
                          left(c.content, 400) AS excerpt
                   FROM kg_mentions m JOIN document_chunks c ON c.id = m.chunk_id JOIN documents d ON
                       d.id = m.document_id
                   WHERE m.entity_id = %s ORDER BY d.title, c.chunk_index LIMIT 100""",
                (entity_id,),
            )
            entity["mentions"] = list(await cur.fetchall())
            return entity

    # ------------------------------------------------------------------ retrieval
    async def link(self, org: UUID, kb_id: UUID, normalized_query: str) -> list[dict[str, Any]]:
        """Entities whose (normalized) name occurs in the question as whole words; longest names first."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT id, name, normalized, type FROM kg_entities
                   WHERE knowledge_base_id = %s AND length(normalized) >= 3
                     AND position(' ' || normalized || ' ' IN %s) > 0
                   ORDER BY length(normalized) DESC, name LIMIT %s""",
                (kb_id, f" {normalized_query} ", MAX_LINKED),
            )
            return list(await cur.fetchall())

    async def relations_of(self, org: UUID, kb_id: UUID, entity_ids: list[UUID]) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT r.id, r.type, r.source_id, r.target_id, s.name AS source_name, t.name AS
                    target_name,
                          ARRAY(SELECT ev.chunk_id FROM kg_relation_evidence ev WHERE ev.relation_id =
                              r.id) AS chunk_ids
                   FROM kg_relations r JOIN kg_entities s ON s.id = r.source_id JOIN kg_entities t ON
                       t.id = r.target_id
                   WHERE r.knowledge_base_id = %s AND (r.source_id = ANY(%s) OR r.target_id = ANY(%s))
                   ORDER BY r.created_at LIMIT %s""",
                (kb_id, entity_ids, entity_ids, MAX_RELATIONS_PER_HOP),
            )
            return list(await cur.fetchall())

    async def mention_chunks(self, org: UUID, entity_ids: list[UUID]) -> dict[UUID, list[UUID]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT entity_id, chunk_id FROM kg_mentions WHERE entity_id = ANY(%s)", (entity_ids,)
            )
            out: dict[UUID, list[UUID]] = {}
            for r in await cur.fetchall():
                out.setdefault(r["entity_id"], []).append(r["chunk_id"])
            return out

    async def chunks(
        self, org: UUID, kb_id: UUID, chunk_ids: list[UUID], filters: Filters
    ) -> list[dict[str, Any]]:
        where, params = filters.sql()
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {HIT_COLUMNS} FROM document_chunks c JOIN documents d ON d.id = c.document_id
                    WHERE c.knowledge_base_id = %s AND c.id = ANY(%s){where}""",  # noqa: S608
                (kb_id, chunk_ids, *params),
            )
            return list(await cur.fetchall())

    async def export(self, org: UUID, kb_id: UUID) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The knowledge base's topology, for the optional Neo4j mirror."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT id, name, normalized, type FROM kg_entities WHERE knowledge_base_id = %s", (kb_id,)
            )
            entities = list(await cur.fetchall())
            cur = await conn.execute(
                """SELECT r.id, r.type, r.source_id, r.target_id,
                          ARRAY(SELECT ev.chunk_id FROM kg_relation_evidence ev WHERE ev.relation_id = r.id)
                            AS chunk_ids
                   FROM kg_relations r WHERE r.knowledge_base_id = %s""",
                (kb_id,),
            )
            return entities, list(await cur.fetchall())

    # ------------------------------------------------------------------ communities
    async def graph_for_communities(
        self, org: UUID, kb_id: UUID
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT e.id, e.name, e.type,
                          ARRAY(SELECT m.chunk_id FROM kg_mentions m WHERE m.entity_id = e.id LIMIT 20)
                              AS chunk_ids
                   FROM kg_entities e WHERE e.knowledge_base_id = %s""",
                (kb_id,),
            )
            entities = list(await cur.fetchall())
            cur = await conn.execute(
                """SELECT r.id, r.type, r.source_id, r.target_id,
                          ARRAY(SELECT ev.chunk_id FROM kg_relation_evidence ev WHERE ev.relation_id =
                              r.id LIMIT 5) AS chunk_ids
                   FROM kg_relations r WHERE r.knowledge_base_id = %s""",
                (kb_id,),
            )
            return entities, list(await cur.fetchall())

    async def chunk_texts(self, org: UUID, chunk_ids: list[UUID]) -> dict[UUID, dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT c.id, c.content, c.chunk_index, c.page_number, c.metadata, c.document_version,
                          d.id AS document_id, d.title
                   FROM document_chunks c JOIN documents d ON d.id = c.document_id WHERE c.id = ANY(%s)""",
                (chunk_ids,),
            )
            return {r["id"]: r for r in await cur.fetchall()}

    async def replace_communities(self, org: UUID, kb_id: UUID, rows: list[dict[str, Any]]) -> None:
        async with self.db.tenant(org) as conn:
            await drop_communities(conn, kb_id)
            for r in rows:
                await conn.execute(
                    """INSERT INTO kg_communities (organization_id, knowledge_base_id, title, summary,
                        entity_ids,
                         chunk_ids, model) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                    (org, kb_id, r["title"], r["summary"], r["entity_ids"], r["chunk_ids"], r["model"]),
                )

    async def communities(self, org: UUID, kb_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT id, title, summary, entity_ids, chunk_ids, model, created_at,
                          cardinality(entity_ids) AS size
                   FROM kg_communities WHERE knowledge_base_id = %s ORDER BY cardinality(entity_ids)
                       DESC, title""",
                (kb_id,),
            )
            return list(await cur.fetchall())
