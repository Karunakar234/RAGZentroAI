"""Tenant- and user-scoped persistence for memories (V13). Every query filters by user_key as well as RLS."""

from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation

from ai_engine.db import Database

COLUMNS = """id, kind, category, content, status, replaces, source_kind, source_id, use_count, last_used_at,
    embedding_model, created_at, updated_at"""


class MemoryStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def settings(self, org: UUID, user: str) -> dict[str, bool]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT paused, recall FROM memory_settings WHERE user_key = %s", (user,)
            )
            row = await cur.fetchone()
            return (
                {"paused": bool(row["paused"]), "recall": bool(row["recall"])}
                if row
                else {"paused": False, "recall": True}
            )

    async def save_settings(
        self, org: UUID, user: str, paused: bool | None, recall: bool | None
    ) -> dict[str, bool]:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                """INSERT INTO memory_settings (organization_id, user_key, paused, recall)
                   VALUES (%s, %s, coalesce(%s, false), coalesce(%s, true))
                   ON CONFLICT (organization_id, user_key) DO UPDATE SET
                     paused = coalesce(%s, memory_settings.paused), recall = coalesce(%s, memory_settings.recall),
                     updated_at = now()""",
                (org, user, paused, recall, paused, recall),
            )
        return await self.settings(org, user)

    async def active(self, org: UUID, user: str, limit: int = 500) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {COLUMNS}, normalized, embedding::text AS embedding FROM memories
                    WHERE user_key = %s AND status = 'active' ORDER BY updated_at DESC LIMIT %s""",  # noqa: S608
                (user, limit),
            )
            return list(await cur.fetchall())

    async def list_memories(
        self, org: UUID, user: str, q: str | None, kind: str | None, include_history: bool, limit: int
    ) -> list[dict[str, Any]]:
        where, args = ["user_key = %s"], [user]
        if not include_history:
            where.append("status = 'active'")
        if kind:
            where.append("kind = %s")
            args.append(kind)
        if q:
            where.append("content ILIKE %s")
            args.append("%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {COLUMNS} FROM memories WHERE {' AND '.join(where)} ORDER BY updated_at DESC LIMIT %s",  # noqa: S608
                (*args, limit),
            )
            return list(await cur.fetchall())

    async def get(self, org: UUID, user: str, memory_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {COLUMNS}, normalized FROM memories WHERE id = %s AND user_key = %s",  # noqa: S608
                (memory_id, user),
            )
            return await cur.fetchone()

    async def add(
        self,
        org: UUID,
        user: str,
        *,
        kind: str,
        category: str,
        content: str,
        normalized: str,
        embedding: list[float] | None,
        embedding_model: str | None,
        source_kind: str,
        source_id: UUID | None,
        replaces: UUID | None = None,
    ) -> UUID | None:
        """Insert (and supersede `replaces` in the same transaction). None when an identical one is active."""
        vec = "[" + ",".join(f"{v:.6f}" for v in embedding) + "]" if embedding else None
        try:
            async with self.db.tenant(org) as conn:
                if replaces is not None:
                    await conn.execute(
                        "UPDATE memories SET status = 'superseded', updated_at = now() WHERE id = %s AND user_key = %s",
                        (replaces, user),
                    )
                cur = await conn.execute(
                    """INSERT INTO memories (organization_id, user_key, kind, category, content, normalized, embedding,
                         embedding_model, source_kind, source_id, replaces)
                       VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s, %s) RETURNING id""",
                    (
                        org,
                        user,
                        kind,
                        category,
                        content,
                        normalized,
                        vec,
                        embedding_model,
                        source_kind,
                        source_id,
                        replaces,
                    ),
                )
                row = await cur.fetchone()
                assert row is not None
                new_id: UUID = row["id"]
                return new_id
        except UniqueViolation:
            return None

    async def mark_used(self, org: UUID, user: str, ids: list[UUID]) -> None:
        if not ids:
            return
        async with self.db.tenant(org) as conn:
            await conn.execute(
                """UPDATE memories SET use_count = use_count + 1, last_used_at = now()
                   WHERE user_key = %s AND id = ANY(%s)""",
                (user, ids),
            )

    async def delete(self, org: UUID, user: str, memory_id: UUID) -> bool:
        """Hard delete, with its earlier versions."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """WITH RECURSIVE chain AS (
                       SELECT id, replaces FROM memories WHERE id = %s AND user_key = %s
                       UNION SELECT m.id, m.replaces FROM memories m JOIN chain c ON m.id = c.replaces
                   ) DELETE FROM memories WHERE id IN (SELECT id FROM chain) AND user_key = %s""",
                (memory_id, user, user),
            )
            return cur.rowcount > 0

    async def delete_all(self, org: UUID, user: str) -> int:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM memories WHERE user_key = %s", (user,))
            return cur.rowcount

    async def expire(self, org: UUID, user: str, days: int) -> int:
        """Hard-delete memories not used (or created) within `days`."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """DELETE FROM memories WHERE user_key = %s
                   AND coalesce(last_used_at, updated_at) < now() - make_interval(days => %s)""",
                (user, days),
            )
            return cur.rowcount

    async def summary_of(self, org: UUID, user: str, conversation_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {COLUMNS} FROM memories WHERE user_key = %s AND kind = 'summary' AND status = 'active'
                    AND source_id = %s""",  # noqa: S608
                (user, conversation_id),
            )
            return await cur.fetchone()

    async def user_messages(self, org: UUID, conversation_id: UUID, limit: int) -> list[str]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT content FROM messages WHERE conversation_id = %s AND role = 'user'
                   ORDER BY created_at DESC LIMIT %s""",
                (conversation_id, limit),
            )
            return [r["content"] for r in reversed(list(await cur.fetchall()))]

    async def count_user_messages(self, org: UUID, conversation_id: UUID) -> int:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT count(*) AS n FROM messages WHERE conversation_id = %s AND role = 'user'",
                (conversation_id,),
            )
            row = await cur.fetchone()
            return int(row["n"]) if row else 0
