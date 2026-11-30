"""Tenant-scoped persistence for knowledge bases, documents, versions, chunks and ingestion jobs.

Every method opens `Database.tenant(org)`, so row-level security limits it to one organization.
The only cross-tenant calls are the two SECURITY DEFINER worker functions from V4, used by
`claim_job` and `requeue_stale`.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from ai_engine.db import Database
from ai_engine.graph.extract import ChunkFacts
from ai_engine.ingestion.chunker import Chunk


def _graph() -> Any:
    # imported lazily: graph.store builds on retrieval.store, which builds on this module
    from ai_engine.graph import store

    return store


SUPPORTED_DIMENSIONS = (384, 512, 768, 1024, 1536)


# columns a client may set (validated by the API model and by database CHECK constraints)
RETRIEVAL_SETTINGS = (
    "text_search_config",
    "retrieval_strategy",
    "vector_weight",
    "keyword_weight",
    "rerank_model",
    "rerank_method",
)
MEDIA_SETTINGS = ("ocr", "vision_model")
UPDATABLE = (
    "name",
    "description",
    "embedding_model",
    "embedding_dimensions",
    "graph_model",
    *MEDIA_SETTINGS,
    *RETRIEVAL_SETTINGS,
)
# a change of these re-indexes every document (graph_model only when it is set to a model, not cleared;
# ocr and vision_model in both directions, because their text lives in the chunks)
REINDEX_TRIGGERS = (
    "embedding_model",
    "embedding_dimensions",
    "text_search_config",
    "graph_model",
    "ocr",
    "vision_model",
)


class DuplicateName(Exception):
    pass


@dataclass(frozen=True)
class Completion:
    """Result of IngestionStore.complete: whether this version was stored, and the storage keys of the
    previous version's assets, removed from the database in the same transaction (delete the files)."""

    ok: bool
    stale_keys: list[str]

    def __bool__(self) -> bool:
        return self.ok


@dataclass(frozen=True)
class ClaimedJob:
    job_id: UUID
    organization_id: UUID


def vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


KB_COLUMNS = """kb.id, kb.name, kb.description, kb.embedding_model, kb.embedding_dimensions, kb.chunk_size,
    kb.chunk_overlap, kb.text_search_config, kb.retrieval_strategy, kb.vector_weight, kb.keyword_weight,
    kb.rerank_model, kb.rerank_method, kb.graph_model, kb.ocr, kb.vision_model, kb.answer_defaults, kb.created_at,
    kb.updated_at,
    (SELECT count(*) FROM documents d WHERE d.knowledge_base_id = kb.id) AS document_count,
    (SELECT coalesce(sum(d.chunk_count), 0) FROM documents d WHERE d.knowledge_base_id = kb.id) AS chunk_count"""

DOC_COLUMNS = """d.id, d.knowledge_base_id, d.title, d.source_uri, d.mime_type, d.content_sha256, d.version, d.status,
    d.size_bytes, d.chunk_count, d.indexed_at, d.error_code, d.error_message, d.created_at, d.updated_at,
    d.graph_status, d.graph_chunks_failed, d.media, d.connector_id,
    j.id AS job_id, j.status AS job_status, j.stage AS job_stage, j.progress AS job_progress,
    j.attempts AS job_attempts, j.max_attempts AS job_max_attempts, j.run_after AS job_run_after"""

DOC_FROM = """documents d LEFT JOIN LATERAL (
    SELECT * FROM ingestion_jobs ij WHERE ij.document_id = d.id ORDER BY ij.created_at DESC LIMIT 1) j ON true"""


class IngestionStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------------ knowledge bases
    async def create_kb(
        self,
        org: UUID,
        *,
        name: str,
        description: str | None,
        embedding_model: str,
        dimensions: int,
        chunk_size: int,
        chunk_overlap: int,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        extra = {
            k: v
            for k, v in (settings or {}).items()
            if k in (*RETRIEVAL_SETTINGS, "graph_model", *MEDIA_SETTINGS)
        }
        cols = "".join(f", {k}" for k in extra)
        marks = ", %s" * len(extra)
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    f"""INSERT INTO knowledge_bases (organization_id, name, description, embedding_model,
                         embedding_dimensions, chunk_size, chunk_overlap{cols})
                       VALUES (%s, %s, %s, %s, %s, %s, %s{marks}) RETURNING id""",  # noqa: S608 - whitelisted columns
                    (
                        org,
                        name,
                        description,
                        embedding_model,
                        dimensions,
                        chunk_size,
                        chunk_overlap,
                        *extra.values(),
                    ),
                )
                row = await cur.fetchone()
                assert row is not None
                kb = await self._kb(conn, row["id"])
        except UniqueViolation as exc:
            raise DuplicateName(name) from exc
        assert kb is not None
        return kb

    async def update_kb(
        self, org: UUID, kb_id: UUID, changes: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, int]:
        """Apply whitelisted changes. If the embedding model, its dimension or the text-search language
        changed, every document is queued for re-indexing. Returns (kb, documents_requeued)."""
        changes = {k: v for k, v in changes.items() if k in UPDATABLE}
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    "SELECT embedding_model, embedding_dimensions, text_search_config, graph_model, ocr, vision_model "
                    "FROM knowledge_bases "
                    "WHERE id = %s FOR UPDATE",
                    (kb_id,),
                )
                before = await cur.fetchone()
                if before is None:
                    return None, 0
                if changes:
                    sets = ", ".join(f"{k} = %s" for k in changes)
                    await conn.execute(
                        f"UPDATE knowledge_bases SET {sets}, updated_at = now() WHERE id = %s",  # noqa: S608
                        (*changes.values(), kb_id),
                    )
                requeued = 0
                if "graph_model" in changes and changes["graph_model"] is None and before["graph_model"]:
                    await _graph().clear(conn, kb_id)  # switching the graph off needs no re-indexing
                if any(
                    k in changes
                    and changes[k] != before[k]
                    and not (k == "graph_model" and changes[k] is None)
                    for k in REINDEX_TRIGGERS
                ):
                    requeued = await self._requeue_all(conn, org, kb_id)
                return await self._kb(conn, kb_id), requeued
        except UniqueViolation as exc:
            raise DuplicateName(str(changes.get("name"))) from exc

    async def _requeue_all(self, conn: AsyncConnection[DictRow], org: UUID, kb_id: UUID) -> int:
        await conn.execute(
            """UPDATE ingestion_jobs SET status = 'cancelled', finished_at = now()
               WHERE status = 'queued' AND document_id IN (SELECT id FROM documents WHERE knowledge_base_id = %s)""",
            (kb_id,),
        )
        cur = await conn.execute(
            """INSERT INTO ingestion_jobs (organization_id, document_id, document_version, correlation_id)
               SELECT %s, d.id, (SELECT max(v.version) FROM document_versions v WHERE v.document_id = d.id), 'reindex'
               FROM documents d WHERE d.knowledge_base_id = %s
                 AND EXISTS (SELECT 1 FROM document_versions v WHERE v.document_id = d.id)""",
            (org, kb_id),
        )
        await conn.execute(
            "UPDATE documents SET status = 'pending', updated_at = now() WHERE knowledge_base_id = %s",
            (kb_id,),
        )
        return cur.rowcount

    async def _kb(self, conn: AsyncConnection[DictRow], kb_id: UUID) -> dict[str, Any] | None:
        cur = await conn.execute(f"SELECT {KB_COLUMNS} FROM knowledge_bases kb WHERE kb.id = %s", (kb_id,))  # noqa: S608
        return await cur.fetchone()

    async def get_kb(self, org: UUID, kb_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            return await self._kb(conn, kb_id)

    async def list_kbs(self, org: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {KB_COLUMNS} FROM knowledge_bases kb ORDER BY kb.name")  # noqa: S608
            return list(await cur.fetchall())

    async def delete_kb(self, org: UUID, kb_id: UUID) -> list[UUID] | None:
        """Delete a KB (cascades to documents, versions, chunks, jobs). Returns deleted document ids."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("SELECT id FROM documents WHERE knowledge_base_id = %s", (kb_id,))
            doc_ids = [r["id"] for r in await cur.fetchall()]
            cur = await conn.execute("DELETE FROM knowledge_bases WHERE id = %s", (kb_id,))
            return doc_ids if cur.rowcount else None

    # ------------------------------------------------------------------ documents
    async def register_upload(
        self,
        org: UUID,
        kb_id: UUID,
        *,
        filename: str,
        sha256: str,
        size: int,
        mime: str,
        storage_key_for: Any,
        max_attempts: int,
        correlation_id: str,
        source_uri: str | None = None,
        connector_id: UUID | None = None,
    ) -> tuple[str, dict[str, Any], str | None]:
        """Create a document (or a new version of an existing one) plus a queued job, atomically.

        Returns (outcome, document, storage_key) where outcome is "created", "new_version" or
        "duplicate". For "duplicate" nothing is written and storage_key is None.
        """
        source_uri = source_uri or f"upload://{filename}"  # connectors pass the item's URL or path (v0.12)
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {DOC_COLUMNS} FROM {DOC_FROM} WHERE d.knowledge_base_id = %s AND d.content_sha256 = %s",  # noqa: S608
                (kb_id, sha256),
            )
            same = await cur.fetchone()
            if same is not None:
                return "duplicate", same, None

            cur = await conn.execute(
                """SELECT d.id, (SELECT max(v.version) FROM document_versions v WHERE v.document_id = d.id) AS version
                   FROM documents d WHERE d.knowledge_base_id = %s AND d.source_uri = %s FOR UPDATE OF d""",
                (kb_id, source_uri),
            )
            existing = await cur.fetchone()
            if existing is None:
                cur = await conn.execute(
                    """INSERT INTO documents (organization_id, knowledge_base_id, title, source_uri, mime_type,
                         content_sha256, size_bytes, status, connector_id)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', %s)
                       RETURNING id, version""",
                    (org, kb_id, filename, source_uri, mime, sha256, size, connector_id),
                )
                row = await cur.fetchone()
                assert row is not None
                doc_id, version, outcome = row["id"], 1, "created"
            else:
                # The current version stays searchable until the new one is fully indexed.
                doc_id, version, outcome = existing["id"], existing["version"] + 1, "new_version"
                await conn.execute(
                    """UPDATE documents SET status = 'pending', error_code = NULL, error_message = NULL,
                         updated_at = now() WHERE id = %s""",
                    (doc_id,),
                )
            key = storage_key_for(doc_id, version)
            await conn.execute(
                """INSERT INTO document_versions (organization_id, document_id, version, content_sha256, size_bytes,
                     mime_type, storage_key) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (org, doc_id, version, sha256, size, mime, key),
            )
            await conn.execute(
                """INSERT INTO ingestion_jobs (organization_id, document_id, document_version, max_attempts, correlation_id)
                   VALUES (%s, %s, %s, %s, %s)""",
                (org, doc_id, version, max_attempts, correlation_id),
            )
            cur = await conn.execute(f"SELECT {DOC_COLUMNS} FROM {DOC_FROM} WHERE d.id = %s", (doc_id,))  # noqa: S608
            doc = await cur.fetchone()
            assert doc is not None
            return outcome, doc, key

    async def list_documents(self, org: UUID, kb_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {DOC_COLUMNS} FROM {DOC_FROM} WHERE d.knowledge_base_id = %s ORDER BY d.created_at DESC",  # noqa: S608
                (kb_id,),
            )
            return list(await cur.fetchall())

    async def get_document(self, org: UUID, doc_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {DOC_COLUMNS} FROM {DOC_FROM} WHERE d.id = %s", (doc_id,))  # noqa: S608
            doc = await cur.fetchone()
            if doc is None:
                return None
            cur = await conn.execute(
                """SELECT version, content_sha256, size_bytes, mime_type, created_at FROM document_versions
                   WHERE document_id = %s ORDER BY version DESC""",
                (doc_id,),
            )
            doc["versions"] = list(await cur.fetchall())
            cur = await conn.execute(
                """SELECT id, document_version, status, stage, progress, attempts, max_attempts, error_code,
                          error_message, created_at, started_at, finished_at
                   FROM ingestion_jobs WHERE document_id = %s ORDER BY created_at DESC LIMIT 10""",
                (doc_id,),
            )
            doc["jobs"] = list(await cur.fetchall())
            return doc

    async def assets(self, org: UUID, doc_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT id, document_version, kind, page_number, width, height, size_bytes, mime_type, created_at
                   FROM document_assets WHERE document_id = %s ORDER BY page_number NULLS LAST, created_at""",
                (doc_id,),
            )
            return list(await cur.fetchall())

    async def asset(self, org: UUID, doc_id: UUID, asset_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT id, storage_key, mime_type, sha256 FROM document_assets WHERE id = %s AND document_id = %s",
                (asset_id, doc_id),
            )
            return await cur.fetchone()

    async def delete_document(self, org: UUID, doc_id: UUID) -> UUID | None:
        """Delete a document; returns its knowledge base id, or None if it did not exist."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "DELETE FROM documents WHERE id = %s RETURNING knowledge_base_id", (doc_id,)
            )
            row = await cur.fetchone()
            if row is None:
                return None
            if await _graph().prune(conn, row["knowledge_base_id"]):  # facts only this document supported
                await _graph().drop_communities(conn, row["knowledge_base_id"])
            kb_id: UUID = row["knowledge_base_id"]
            return kb_id

    async def chunks(self, org: UUID, doc_id: UUID, limit: int, offset: int) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT c.chunk_index, c.content, c.page_number, c.metadata, c.token_count, c.document_version
                   FROM document_chunks c WHERE c.document_id = %s ORDER BY c.chunk_index LIMIT %s OFFSET %s""",
                (doc_id, limit, offset),
            )
            return list(await cur.fetchall())

    async def requeue_document(self, org: UUID, doc_id: UUID, max_attempts: int, correlation_id: str) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT (SELECT max(v.version) FROM document_versions v WHERE v.document_id = d.id) AS version
                   FROM documents d WHERE d.id = %s FOR UPDATE OF d""",
                (doc_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return False
            await conn.execute(
                """UPDATE ingestion_jobs SET status = 'cancelled', finished_at = now()
                   WHERE document_id = %s AND status = 'queued'""",
                (doc_id,),
            )
            await conn.execute(
                """INSERT INTO ingestion_jobs (organization_id, document_id, document_version, max_attempts, correlation_id)
                   VALUES (%s, %s, %s, %s, %s)""",
                (org, doc_id, row["version"], max_attempts, correlation_id),
            )
            await conn.execute(
                "UPDATE documents SET status = 'pending', error_code = NULL, error_message = NULL, "
                "updated_at = now() WHERE id = %s",
                (doc_id,),
            )
            return True

    # ------------------------------------------------------------------ jobs (worker side)
    async def claim_job(self, worker: str) -> ClaimedJob | None:
        async with self.db.pool.connection() as conn, conn.transaction():
            cur = await conn.execute("SELECT job_id, organization_id FROM claim_ingestion_job(%s)", (worker,))
            row = await cur.fetchone()
        return ClaimedJob(row["job_id"], row["organization_id"]) if row else None

    async def requeue_stale(self, stale_seconds: int) -> int:
        async with self.db.pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT requeue_stale_ingestion_jobs(make_interval(secs => %s)) AS n", (stale_seconds,)
            )
            row = await cur.fetchone()
        return int(row["n"]) if row else 0

    async def job_context(self, org: UUID, job_id: UUID) -> dict[str, Any] | None:
        """Everything the worker needs for one job, or None if the document was deleted meanwhile."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT j.id AS job_id, j.document_id, j.document_version, j.attempts, j.max_attempts,
                          j.correlation_id, v.storage_key, v.mime_type, d.title,
                          kb.id AS knowledge_base_id, kb.embedding_model, kb.embedding_dimensions,
                          kb.chunk_size, kb.chunk_overlap, kb.text_search_config, kb.graph_model,
                          kb.ocr, kb.vision_model
                   FROM ingestion_jobs j
                   JOIN documents d ON d.id = j.document_id
                   JOIN document_versions v ON v.document_id = j.document_id AND v.version = j.document_version
                   JOIN knowledge_bases kb ON kb.id = d.knowledge_base_id
                   WHERE j.id = %s""",
                (job_id,),
            )
            return await cur.fetchone()

    async def update_progress(self, org: UUID, job_id: UUID, stage: str, progress: int) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                "UPDATE ingestion_jobs SET stage = %s, progress = %s, heartbeat_at = now() WHERE id = %s",
                (stage, progress, job_id),
            )
            await conn.execute(
                """UPDATE documents SET status = 'processing', updated_at = now()
                   WHERE id = (SELECT document_id FROM ingestion_jobs WHERE id = %s) AND status = 'pending'""",
                (job_id,),
            )

    async def complete(
        self,
        org: UUID,
        ctx: dict[str, Any],
        chunks: list[Chunk],
        vectors: list[list[float]],
        facts: list[ChunkFacts | None] | None = None,
        graph_status: str = "off",
        *,
        assets: list[dict[str, Any]] | None = None,
        media: dict[str, Any] | None = None,
    ) -> "Completion":
        """Atomically replace the document's chunks (and the graph facts they support) with the new
        version's and mark it indexed. `facts[i]` belongs to `chunks[i]`; None means extraction failed."""
        dim = len(vectors[0]) if vectors else None
        async with self.db.tenant(org) as conn:
            # lock the document; our version must still be the newest one uploaded
            cur = await conn.execute(
                """SELECT (SELECT max(v.version) FROM document_versions v WHERE v.document_id = d.id) AS version
                   FROM documents d WHERE d.id = %s FOR UPDATE OF d""",
                (ctx["document_id"],),
            )
            row = await cur.fetchone()
            if row is None or row["version"] != ctx["document_version"]:
                # deleted, or a newer version was uploaded while we worked: our result is obsolete
                await conn.execute(
                    "UPDATE ingestion_jobs SET status = 'cancelled', finished_at = now() WHERE id = %s",
                    (ctx["job_id"],),
                )
                return Completion(False, [])
            await conn.execute("DELETE FROM document_chunks WHERE document_id = %s", (ctx["document_id"],))
            cur = await conn.execute(
                "DELETE FROM document_assets WHERE document_id = %s RETURNING storage_key",
                (ctx["document_id"],),
            )
            stale_keys = [r["storage_key"] for r in await cur.fetchall()]
            for a in assets or []:
                await conn.execute(
                    """INSERT INTO document_assets (id, organization_id, document_id, document_version, kind,
                         page_number, width, height, size_bytes, mime_type, storage_key, sha256)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'image/png', %s, %s)""",
                    (
                        a["id"],
                        org,
                        ctx["document_id"],
                        ctx["document_version"],
                        a["kind"],
                        a["page"],
                        a["width"],
                        a["height"],
                        a["size_bytes"],
                        a["storage_key"],
                        a["sha256"],
                    ),
                )
            async with conn.cursor() as cur2:
                await cur2.executemany(
                    """INSERT INTO document_chunks (organization_id, knowledge_base_id, document_id, document_version,
                         chunk_index, content, token_count, page_number, metadata, embedding, embedding_dim,
                         search_tsv)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s,
                         setweight(to_tsvector(%s::regconfig, %s), 'A') || setweight(to_tsvector(%s::regconfig, %s), 'B'))""",
                    [
                        (
                            org,
                            ctx["knowledge_base_id"],
                            ctx["document_id"],
                            ctx["document_version"],
                            c.index,
                            c.content,
                            max(1, len(c.content) // 4),
                            c.page,
                            Jsonb(c.metadata()),
                            vector_literal(v),
                            dim,
                            ctx["text_search_config"],
                            " ".join(c.headings),
                            ctx["text_search_config"],
                            c.content,
                        )
                        for c, v in zip(chunks, vectors, strict=True)
                    ],
                )
            changed = 0
            if facts:
                cur = await conn.execute(
                    "SELECT id, chunk_index FROM document_chunks WHERE document_id = %s",
                    (ctx["document_id"],),
                )
                ids = {r["chunk_index"]: r["id"] for r in await cur.fetchall()}
                pairs = [
                    (ids[c.index], f) for c, f in zip(chunks, facts, strict=False) if f and not f.empty()
                ]
                changed += await _graph().save_facts(
                    conn, org, ctx["knowledge_base_id"], ctx["document_id"], pairs
                )
            changed += await _graph().prune(conn, ctx["knowledge_base_id"])  # facts of the replaced chunks
            if changed:
                await _graph().drop_communities(conn, ctx["knowledge_base_id"])
            failed = sum(1 for f in (facts or []) if f is None) + max(0, len(chunks) - len(facts or []))
            await conn.execute(
                "UPDATE documents SET graph_status = %s, graph_chunks_failed = %s, media = %s WHERE id = %s",
                (
                    graph_status,
                    failed if graph_status != "off" else 0,
                    Jsonb(media or {}),
                    ctx["document_id"],
                ),
            )
            await conn.execute(
                """UPDATE documents SET status = 'indexed', chunk_count = %s, indexed_at = now(), error_code = NULL,
                     error_message = NULL, updated_at = now(),
                     content_sha256 = v.content_sha256, size_bytes = v.size_bytes, mime_type = v.mime_type,
                     version = v.version
                   FROM document_versions v WHERE documents.id = %s AND v.document_id = documents.id AND v.version = %s""",
                (len(chunks), ctx["document_id"], ctx["document_version"]),
            )
            await conn.execute(
                """UPDATE ingestion_jobs SET status = 'succeeded', stage = 'storing', progress = 100,
                     finished_at = now(), heartbeat_at = now(), error_code = NULL, error_message = NULL
                   WHERE id = %s""",
                (ctx["job_id"],),
            )
            return Completion(True, stale_keys)

    async def fail(self, org: UUID, job_id: UUID, *, code: str, message: str, retry_in: float | None) -> str:
        """Record a failure: requeue with backoff when `retry_in` is given and attempts remain, else fail."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT attempts, max_attempts, document_id FROM ingestion_jobs WHERE id = %s", (job_id,)
            )
            job = await cur.fetchone()
            if job is None:
                return "gone"
            if retry_in is not None and job["attempts"] < job["max_attempts"]:
                await conn.execute(
                    """UPDATE ingestion_jobs SET status = 'queued', locked_by = NULL, error_code = %s,
                         error_message = %s, run_after = now() + make_interval(secs => %s) WHERE id = %s""",
                    (code, message, retry_in, job_id),
                )
                return "retrying"
            await conn.execute(
                """UPDATE ingestion_jobs SET status = 'failed', error_code = %s, error_message = %s,
                     finished_at = now() WHERE id = %s""",
                (code, message, job_id),
            )
            await conn.execute(
                """UPDATE documents SET status = CASE WHEN chunk_count > 0 THEN 'indexed' ELSE 'failed' END,
                     error_code = %s, error_message = %s, updated_at = now() WHERE id = %s""",
                (code, message, job["document_id"]),
            )
            return "failed"
