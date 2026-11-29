"""Tenant-scoped persistence for data sources, their tables (with allow-lists) and rows (V11)."""

from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from ai_engine.data.engine import LoadedTable
from ai_engine.data.schema import TypedTable
from ai_engine.db import Database

SOURCE_COLUMNS = """s.id, s.knowledge_base_id, s.name, s.kind, s.connection_hint, s.status,
    s.error_code, s.error_message,
    s.synced_at, s.created_at, s.updated_at"""


ROW_BATCH = 5_000


class DuplicateSource(Exception):
    pass


class DataStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create_source(
        self,
        org: UUID,
        kb_id: UUID,
        name: str,
        kind: str,
        *,
        source_id: UUID | None = None,
        ciphertext: bytes | None = None,
        tables: list[TypedTable] | None = None,
        nonce: bytes | None = None,
        hint: str | None = None,
    ) -> dict[str, Any]:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    """INSERT INTO data_sources (id, organization_id, knowledge_base_id, name, kind,
                         connection_ciphertext, connection_nonce, connection_hint)
                       VALUES (coalesce(%s, gen_random_uuid()), %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                    (source_id, org, kb_id, name, kind, ciphertext, nonce, hint),
                )
                row = await cur.fetchone()
                assert row is not None
                await self._insert_tables(conn, org, row["id"], tables or [])  # same transaction
        except UniqueViolation as exc:
            raise DuplicateSource(name) from exc
        source = await self.get_source(org, row["id"])
        assert source is not None
        return source

    async def get_source(self, org: UUID, source_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {SOURCE_COLUMNS} FROM data_sources s WHERE s.id = %s",  # noqa: S608
                (source_id,),
            )
            return await cur.fetchone()

    async def connection(self, org: UUID, source_id: UUID) -> tuple[bytes, bytes] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT connection_ciphertext, connection_nonce FROM data_sources "
                "WHERE id = %s AND kind = 'postgres'",
                (source_id,),
            )
            row = await cur.fetchone()
            return (bytes(row["connection_ciphertext"]), bytes(row["connection_nonce"])) if row else None

    async def table_names(self, org: UUID, kb_id: UUID, exclude_source: UUID | None = None) -> set[str]:
        """SQL names already used in a knowledge base (names are unique per knowledge base on import)."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT t.sql_name FROM data_tables t JOIN data_sources s ON s.id = t.source_id
                   WHERE s.knowledge_base_id = %s AND s.id IS DISTINCT FROM %s""",
                (kb_id, exclude_source),
            )
            return {r["sql_name"] for r in await cur.fetchall()}

    async def list_sources(self, org: UUID, kb_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {SOURCE_COLUMNS} FROM data_sources s "  # noqa: S608
                "WHERE s.knowledge_base_id = %s ORDER BY s.name",
                (kb_id,),
            )
            sources = list(await cur.fetchall())
            cur = await conn.execute(
                """SELECT t.id, t.source_id, t.sql_name, t.original_name, t.columns, t.enabled,
                    t.row_count, t.created_at
                   FROM data_tables t JOIN data_sources s ON s.id = t.source_id
                   WHERE s.knowledge_base_id = %s ORDER BY t.sql_name""",
                (kb_id,),
            )
            tables = list(await cur.fetchall())
        for s in sources:
            s["tables"] = [t for t in tables if t["source_id"] == s["id"]]
        return sources

    @staticmethod
    async def _insert_tables(conn: Any, org: UUID, source_id: UUID, tables: list[TypedTable]) -> None:
        for t in tables:
            cur = await conn.execute(
                """INSERT INTO data_tables
                     (organization_id, source_id, sql_name, original_name, columns, row_count)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (org, source_id, t.sql_name, t.original_name, Jsonb(t.columns), len(t.rows)),
            )
            row = await cur.fetchone()
            assert row is not None
            # COPY is not allowed under row-level security: batched INSERT … SELECT FROM unnest instead
            for start in range(0, len(t.rows), ROW_BATCH):
                batch = t.rows[start : start + ROW_BATCH]
                await conn.execute(
                    """INSERT INTO data_rows (organization_id, table_id, row_no, cells)
                       SELECT %s, %s, n, c FROM unnest(%s::int[], %s::jsonb[]) AS u(n, c)""",
                    (org, row["id"], list(range(start, start + len(batch))), [Jsonb(r) for r in batch]),
                )

    async def replace_tables(self, org: UUID, source_id: UUID, tables: list[TypedTable]) -> None:
        """Replace a source's tables in one transaction (a re-import is all or nothing)."""
        async with self.db.tenant(org) as conn:
            await conn.execute("DELETE FROM data_tables WHERE source_id = %s", (source_id,))
            await self._insert_tables(conn, org, source_id, tables)
            await conn.execute(
                """UPDATE data_sources SET status = 'ready', error_code = NULL, error_message = NULL,
                     synced_at = now(), updated_at = now() WHERE id = %s""",
                (source_id,),
            )

    async def mark_failed(self, org: UUID, source_id: UUID, code: str, message: str) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                "UPDATE data_sources SET status = 'failed', error_code = %s, error_message = %s, "
                "updated_at = now() WHERE id = %s",
                (code, message[:1000], source_id),
            )

    async def update_table(
        self, org: UUID, table_id: UUID, enabled: bool | None, allowed: dict[str, bool] | None
    ) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT id, columns FROM data_tables WHERE id = %s FOR UPDATE", (table_id,)
            )
            row = await cur.fetchone()
            if row is None:
                return None
            columns = row["columns"]
            for c in columns:
                if allowed and c["name"] in allowed:
                    c["allowed"] = bool(allowed[c["name"]])
            await conn.execute(
                "UPDATE data_tables SET columns = %s, enabled = coalesce(%s, enabled) WHERE id = %s",
                (Jsonb(columns), enabled, table_id),
            )
            cur = await conn.execute(
                """SELECT id, source_id, sql_name, original_name, columns, enabled, row_count, created_at
                   FROM data_tables WHERE id = %s""",
                (table_id,),
            )
            return await cur.fetchone()

    async def preview(self, org: UUID, table_id: UUID, limit: int) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT id, sql_name, original_name, columns, enabled, row_count FROM data_tables "
                "WHERE id = %s",
                (table_id,),
            )
            table = await cur.fetchone()
            if table is None:
                return None
            cur = await conn.execute(
                "SELECT cells FROM data_rows WHERE table_id = %s ORDER BY row_no LIMIT %s", (table_id, limit)
            )
            table["rows"] = [r["cells"] for r in await cur.fetchall()]
            return table

    async def delete_source(self, org: UUID, source_id: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM data_sources WHERE id = %s", (source_id,))
            return cur.rowcount > 0

    async def has_tables(self, org: UUID, kb_ids: list[UUID]) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT EXISTS (SELECT 1 FROM data_tables t JOIN data_sources s ON s.id = t.source_id
                   WHERE s.knowledge_base_id = ANY(%s) AND t.enabled) AS any""",
                (kb_ids,),
            )
            row = await cur.fetchone()
            return bool(row and row["any"])

    async def queryable(self, org: UUID, kb_ids: list[UUID], with_rows: bool = True) -> list[LoadedTable]:
        """Enabled tables of these knowledge bases with ONLY their allowed columns (and those columns'
        values). This is the allow-list boundary: nothing else reaches the query sandbox."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT t.id, t.sql_name, t.columns FROM data_tables t JOIN data_sources s ON
                    s.id = t.source_id
                   WHERE s.knowledge_base_id = ANY(%s) AND t.enabled AND s.status = 'ready' ORDER
                       BY t.sql_name""",
                (kb_ids,),
            )
            tables = list(await cur.fetchall())
            out: list[LoadedTable] = []
            seen: set[str] = set()
            for t in tables:
                if (
                    t["sql_name"] in seen
                ):  # same name in two sources: the first one wins (names are per source)
                    continue
                seen.add(t["sql_name"])
                keep = [i for i, c in enumerate(t["columns"]) if c.get("allowed", True)]
                if not keep:
                    continue
                columns = [{"name": t["columns"][i]["name"], "type": t["columns"][i]["type"]} for i in keep]
                rows: list[list[Any]] = []
                if with_rows:
                    cur = await conn.execute(
                        "SELECT cells FROM data_rows WHERE table_id = %s ORDER BY row_no", (t["id"],)
                    )
                    rows = [
                        [r["cells"][i] if i < len(r["cells"]) else None for i in keep]
                        for r in await cur.fetchall()
                    ]
                out.append(LoadedTable(t["sql_name"], columns, rows))
            return out
