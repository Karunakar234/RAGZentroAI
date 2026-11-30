"""Tenant-scoped persistence for conversations and messages (V5)."""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from ai_engine.db import Database

CONV_COLUMNS = """c.id, c.knowledge_base_id, c.title, c.model, c.created_at, c.updated_at,
    (SELECT count(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count"""


class ConversationStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(self, org: UUID, kb_id: UUID, title: str, model: str) -> UUID:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """INSERT INTO conversations (organization_id, knowledge_base_id, title, model)
                   VALUES (%s, %s, %s, %s) RETURNING id""",
                (org, kb_id, title, model),
            )
            row = await cur.fetchone()
            assert row is not None
            return UUID(str(row["id"]))

    async def get(self, org: UUID, conversation_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {CONV_COLUMNS} FROM conversations c WHERE c.id = %s",  # noqa: S608
                (conversation_id,),
            )
            return await cur.fetchone()

    async def list_for(self, org: UUID, kb_id: UUID | None, limit: int = 50) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            if kb_id is None:
                cur = await conn.execute(
                    f"SELECT {CONV_COLUMNS} FROM conversations c ORDER BY c.updated_at DESC LIMIT %s",  # noqa: S608
                    (limit,),
                )
            else:
                cur = await conn.execute(
                    f"SELECT {CONV_COLUMNS} FROM conversations c WHERE c.knowledge_base_id = %s "  # noqa: S608
                    "ORDER BY c.updated_at DESC LIMIT %s",
                    (kb_id, limit),
                )
            return list(await cur.fetchall())

    async def rename(self, org: UUID, conversation_id: UUID, title: str) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "UPDATE conversations SET title = %s WHERE id = %s", (title, conversation_id)
            )
            return cur.rowcount > 0

    async def delete(self, org: UUID, conversation_id: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM conversations WHERE id = %s", (conversation_id,))
            return cur.rowcount > 0

    async def messages(self, org: UUID, conversation_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT id, role, content, standalone_query, citations, status, model, error_code, usage, plan, created_at
                   FROM messages WHERE conversation_id = %s ORDER BY created_at, id""",
                (conversation_id,),
            )
            return list(await cur.fetchall())

    async def history(self, org: UUID, conversation_id: UUID, limit: int) -> list[dict[str, str]]:
        """The last `limit` successful turns as chat messages (oldest first)."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT role, content FROM messages
                   WHERE conversation_id = %s AND status IN ('complete', 'insufficient_evidence')
                   ORDER BY created_at DESC, id DESC LIMIT %s""",
                (conversation_id, limit),
            )
            rows = list(await cur.fetchall())
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    async def add_message(
        self,
        org: UUID,
        conversation_id: UUID,
        *,
        role: str,
        content: str,
        standalone_query: str | None = None,
        citations: list[dict[str, Any]] | None = None,
        status: str = "complete",
        model: str | None = None,
        error_code: str | None = None,
        usage: dict[str, Any] | None = None,
        plan: dict[str, Any] | None = None,
    ) -> UUID:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """INSERT INTO messages (organization_id, conversation_id, role, content, standalone_query, citations,
                     status, model, error_code, usage, plan)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (
                    org,
                    conversation_id,
                    role,
                    content[:200_000],
                    standalone_query,
                    Jsonb(citations or []),
                    status,
                    model,
                    error_code,
                    Jsonb(usage) if usage is not None else None,
                    Jsonb(plan) if plan is not None else None,
                ),
            )
            row = await cur.fetchone()
            assert row is not None
            await conn.execute(
                "UPDATE conversations SET updated_at = now(), model = coalesce(%s, model) WHERE id = %s",
                (model, conversation_id),
            )
            return UUID(str(row["id"]))
