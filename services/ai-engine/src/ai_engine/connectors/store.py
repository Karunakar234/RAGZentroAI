"""Tenant-scoped persistence for connectors, their items and sync runs (V12)."""

from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from ai_engine.db import Database

COLUMNS = """c.id, c.knowledge_base_id, c.name, c.kind, c.config, c.credential_hint, c.status, c.last_sync_at,
    c.created_at, c.updated_at"""


class DuplicateConnector(Exception):
    pass


class SyncRunning(Exception):
    pass


class ConnectorStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self,
        org: UUID,
        connector_id: UUID,
        kb_id: UUID,
        name: str,
        kind: str,
        config: dict[str, Any],
        credential: tuple[bytes, bytes, str] | None,
    ) -> dict[str, Any]:
        try:
            async with self.db.tenant(org) as conn:
                await conn.execute(
                    """INSERT INTO connectors (id, organization_id, knowledge_base_id, name, kind, config,
                         credential_ciphertext, credential_nonce, credential_hint)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        connector_id,
                        org,
                        kb_id,
                        name,
                        kind,
                        Jsonb(config),
                        *(credential or (None, None, None)),
                    ),
                )
        except UniqueViolation as exc:
            raise DuplicateConnector(name) from exc
        found = await self.get(org, connector_id)
        assert found is not None
        return found

    async def get(self, org: UUID, connector_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {COLUMNS} FROM connectors c WHERE c.id = %s", (connector_id,))  # noqa: S608
            return await cur.fetchone()

    async def credential(self, org: UUID, connector_id: UUID) -> tuple[bytes, bytes] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT credential_ciphertext, credential_nonce FROM connectors WHERE id = %s AND credential_ciphertext IS NOT NULL",
                (connector_id,),
            )
            row = await cur.fetchone()
            return (bytes(row["credential_ciphertext"]), bytes(row["credential_nonce"])) if row else None

    async def list_connectors(self, org: UUID, kb_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {COLUMNS},
                      (SELECT count(*) FROM connector_items i WHERE i.connector_id = c.id AND i.status = 'synced') AS items,
                      (SELECT to_jsonb(s) - 'organization_id' FROM connector_syncs s WHERE s.connector_id = c.id
                       ORDER BY s.started_at DESC LIMIT 1) AS last_sync
                    FROM connectors c WHERE c.knowledge_base_id = %s ORDER BY c.name""",  # noqa: S608
                (kb_id,),
            )
            return list(await cur.fetchall())

    async def update(
        self,
        org: UUID,
        connector_id: UUID,
        *,
        name: str | None = None,
        config: dict[str, Any] | None = None,
        credential: tuple[bytes, bytes, str] | None = None,
        clear_credential: bool = False,
    ) -> None:
        async with self.db.tenant(org) as conn:
            if name is not None:
                await conn.execute(
                    "UPDATE connectors SET name = %s, updated_at = now() WHERE id = %s", (name, connector_id)
                )
            if config is not None:
                await conn.execute(
                    "UPDATE connectors SET config = %s, updated_at = now() WHERE id = %s",
                    (Jsonb(config), connector_id),
                )
            if credential is not None or clear_credential:
                c = credential or (None, None, None)
                await conn.execute(
                    """UPDATE connectors SET credential_ciphertext = %s, credential_nonce = %s, credential_hint = %s,
                         updated_at = now() WHERE id = %s""",
                    (*c, connector_id),
                )

    async def delete(self, org: UUID, connector_id: UUID) -> list[UUID] | None:
        """Delete the connector; returns the ids of the documents it had synced (None if it did not exist)."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT document_id FROM connector_items WHERE connector_id = %s AND document_id IS NOT NULL",
                (connector_id,),
            )
            docs = [r["document_id"] for r in await cur.fetchall()]
            cur = await conn.execute("DELETE FROM connectors WHERE id = %s", (connector_id,))
            return docs if cur.rowcount else None

    # ------------------------------------------------------------------ syncs
    async def start_sync(self, org: UUID, connector_id: UUID, stale_minutes: int = 120) -> UUID:
        async with self.db.tenant(org) as conn:
            # a sync left "running" by a crashed process does not block new ones forever
            await conn.execute(
                """UPDATE connector_syncs SET status = 'failed', error_code = 'interrupted',
                     error_message = 'The sync was interrupted.', finished_at = now()
                   WHERE connector_id = %s AND status = 'running' AND started_at < now() - make_interval(mins => %s)""",
                (connector_id, stale_minutes),
            )
            try:
                cur = await conn.execute(
                    "INSERT INTO connector_syncs (organization_id, connector_id) VALUES (%s, %s) RETURNING id",
                    (org, connector_id),
                )
            except UniqueViolation as exc:
                raise SyncRunning(connector_id) from exc
            row = await cur.fetchone()
            assert row is not None
            await conn.execute("UPDATE connectors SET status = 'syncing' WHERE id = %s", (connector_id,))
            sync_id: UUID = row["id"]
            return sync_id

    async def finish_sync(
        self,
        org: UUID,
        connector_id: UUID,
        sync_id: UUID,
        counts: dict[str, int],
        error: tuple[str, str] | None,
    ) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                """UPDATE connector_syncs SET status = %s, counts = %s, error_code = %s, error_message = %s,
                     finished_at = now() WHERE id = %s""",
                ("failed" if error else "succeeded", Jsonb(counts), *(error or (None, None)), sync_id),
            )
            await conn.execute(
                "UPDATE connectors SET status = %s, last_sync_at = now(), updated_at = now() WHERE id = %s",
                ("failed" if error else "ok", connector_id),
            )

    async def syncs(self, org: UUID, connector_id: UUID, limit: int = 10) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT id, status, counts, error_code, error_message, started_at, finished_at FROM connector_syncs
                   WHERE connector_id = %s ORDER BY started_at DESC LIMIT %s""",
                (connector_id, limit),
            )
            return list(await cur.fetchall())

    # ------------------------------------------------------------------ items
    async def items(self, org: UUID, connector_id: UUID, limit: int = 1000) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT external_id, document_id, content_sha256, version_tag, status, detail, seen_at
                   FROM connector_items WHERE connector_id = %s ORDER BY external_id LIMIT %s""",
                (connector_id, limit),
            )
            return list(await cur.fetchall())

    async def put_item(
        self,
        org: UUID,
        connector_id: UUID,
        external_id: str,
        *,
        document_id: UUID | None,
        sha256: str | None,
        version_tag: str | None,
        status: str,
        detail: str | None,
    ) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                """INSERT INTO connector_items (organization_id, connector_id, external_id, document_id, content_sha256,
                     version_tag, status, detail, seen_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
                   ON CONFLICT (connector_id, external_id) DO UPDATE SET document_id = excluded.document_id,
                     content_sha256 = excluded.content_sha256, version_tag = excluded.version_tag,
                     status = excluded.status, detail = excluded.detail, seen_at = now()""",
                (
                    org,
                    connector_id,
                    external_id[:2000],
                    document_id,
                    sha256,
                    (version_tag or None) and version_tag[:200],
                    status,
                    (detail or None) and detail[:500],
                ),
            )

    async def touch_item(self, org: UUID, connector_id: UUID, external_id: str) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                "UPDATE connector_items SET seen_at = now() WHERE connector_id = %s AND external_id = %s",
                (connector_id, external_id),
            )

    async def drop_items(self, org: UUID, connector_id: UUID, external_ids: list[str]) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                "DELETE FROM connector_items WHERE connector_id = %s AND external_id = ANY(%s)",
                (connector_id, external_ids),
            )
