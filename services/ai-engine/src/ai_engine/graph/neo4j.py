"""Optional Neo4j traversal backend (v0.9), over Neo4j's HTTP Query API with the httpx client the engine
already uses (no driver dependency).

PostgreSQL stays the source of truth: facts are written there, under RLS, in the same transaction as their
chunks. Neo4j holds a mirror of each knowledge base's entity/relation topology, replaced as a whole after
every change, and answers the two traversal questions graph retrieval asks (which entities a question
names; which relations touch a set of entities). Passages are always read back from PostgreSQL under the
caller's organization, so the mirror never returns document text.

Tenancy in Neo4j is enforced in code: every node and relationship carries `org` and `kb`, and every query
matches both from parameters supplied by the engine (never from model or user text). Any Neo4j failure
falls back to PostgreSQL for that search.
"""

import logging
from typing import Any
from uuid import UUID

import httpx

log = logging.getLogger("ai_engine.graph")

MAX_LINKED = 10
MAX_RELATIONS_PER_HOP = 50


class Neo4jError(Exception):
    pass


class Neo4jGraph:
    def __init__(self, url: str, user: str, password: str, database: str, client: httpx.AsyncClient) -> None:
        self.endpoint = f"{url.rstrip('/')}/db/{database}/query/v2"
        self.auth = httpx.BasicAuth(user, password)
        self.client = client

    async def query(self, statement: str, **parameters: Any) -> list[dict[str, Any]]:
        try:
            r = await self.client.post(
                self.endpoint,
                json={"statement": statement, "parameters": parameters},
                auth=self.auth,
                timeout=10,
            )
        except httpx.HTTPError as exc:
            raise Neo4jError("neo4j unreachable") from exc
        if r.status_code >= 400:
            raise Neo4jError(f"neo4j status {r.status_code}")
        body = r.json()
        if body.get("errors"):
            raise Neo4jError("neo4j query error")
        data = body.get("data") or {}
        fields = data.get("fields") or []
        return [dict(zip(fields, row, strict=True)) for row in data.get("values") or []]

    async def setup(self) -> None:
        await self.query("CREATE INDEX entity_scope IF NOT EXISTS FOR (e:Entity) ON (e.org, e.kb)")

    async def replace(
        self, org: UUID, kb_id: UUID, entities: list[dict[str, Any]], relations: list[dict[str, Any]]
    ) -> None:
        """Replace the mirrored topology of one knowledge base."""
        scope = {"org": str(org), "kb": str(kb_id)}
        await self.query("MATCH (e:Entity {org: $org, kb: $kb}) DETACH DELETE e", **scope)
        if entities:
            await self.query(
                """UNWIND $entities AS e
                   CREATE (:Entity {id: e.id, org: $org, kb: $kb, name: e.name, normalized: e.normalized,
                                    type: e.type})""",
                entities=[
                    {"id": str(e["id"]), "name": e["name"], "normalized": e["normalized"], "type": e["type"]}
                    for e in entities
                ],
                **scope,
            )
        if relations:
            await self.query(
                """UNWIND $relations AS r
                   MATCH (a:Entity {id: r.source_id, org: $org, kb: $kb}),
                         (b:Entity {id: r.target_id, org: $org, kb: $kb})
                   CREATE (a)-[:REL {id: r.id, type: r.type, chunk_ids: r.chunk_ids, org: $org,
                                     kb: $kb}]->(b)""",
                relations=[
                    {
                        "id": str(r["id"]),
                        "source_id": str(r["source_id"]),
                        "target_id": str(r["target_id"]),
                        "type": r["type"],
                        "chunk_ids": [str(c) for c in r["chunk_ids"]],
                    }
                    for r in relations
                ],
                **scope,
            )

    async def drop(self, org: UUID, kb_id: UUID) -> None:
        await self.query("MATCH (e:Entity {org: $org, kb: $kb}) DETACH DELETE e", org=str(org), kb=str(kb_id))

    async def link(self, org: UUID, kb_id: UUID, normalized_query: str) -> list[dict[str, Any]]:
        rows = await self.query(
            """MATCH (e:Entity {org: $org, kb: $kb})
               WHERE size(e.normalized) >= 3 AND $q CONTAINS (' ' + e.normalized + ' ')
               RETURN e.id AS id, e.name AS name, e.normalized AS normalized, e.type AS type
               ORDER BY size(e.normalized) DESC, e.name LIMIT $limit""",
            org=str(org),
            kb=str(kb_id),
            q=f" {normalized_query} ",
            limit=MAX_LINKED,
        )
        return [{**r, "id": UUID(r["id"])} for r in rows]

    async def relations_of(self, org: UUID, kb_id: UUID, entity_ids: list[UUID]) -> list[dict[str, Any]]:
        rows = await self.query(
            """MATCH (a:Entity {org: $org, kb: $kb})-[r:REL {org: $org, kb: $kb}]->
                     (b:Entity {org: $org, kb: $kb})
               WHERE a.id IN $ids OR b.id IN $ids
               RETURN r.id AS id, r.type AS type, a.id AS source_id, b.id AS target_id, a.name AS source_name,
                      b.name AS target_name, r.chunk_ids AS chunk_ids
               ORDER BY r.id LIMIT $limit""",
            org=str(org),
            kb=str(kb_id),
            ids=[str(i) for i in entity_ids],
            limit=MAX_RELATIONS_PER_HOP,
        )
        return [
            {
                **r,
                "id": UUID(r["id"]),
                "source_id": UUID(r["source_id"]),
                "target_id": UUID(r["target_id"]),
                "chunk_ids": [UUID(c) for c in r["chunk_ids"]],
            }
            for r in rows
        ]


class GraphMirror:
    """Keeps the Neo4j copy of a knowledge base in step with PostgreSQL. Failures are logged, never raised:
    retrieval falls back to PostgreSQL while the mirror is stale or down."""

    def __init__(self, store: Any, neo4j: Neo4jGraph) -> None:
        self.store = store
        self.neo4j = neo4j

    async def sync(self, org: UUID, kb_id: UUID) -> bool:
        try:
            entities, relations = await self.store.export(org, kb_id)
            await self.neo4j.replace(org, kb_id, entities, relations)
            return True
        except Neo4jError:
            log.warning("neo4j mirror sync failed")
            return False

    async def drop(self, org: UUID, kb_id: UUID) -> None:
        try:
            await self.neo4j.drop(org, kb_id)
        except Neo4jError:
            log.warning("neo4j mirror drop failed")
