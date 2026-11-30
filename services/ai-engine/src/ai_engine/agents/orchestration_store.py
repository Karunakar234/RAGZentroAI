"""Persistence for multi-agent orchestrations (V14). Every query runs under RLS via `Database.tenant`."""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from ai_engine.db import Database

COLUMNS = """id, knowledge_base_id, task, model, status, stop_reason, plan, budgets, agent_budgets, usage, options,
    answer, citations, verification, created_at, updated_at, finished_at"""
UPDATABLE = {"status", "stop_reason", "plan", "usage", "answer", "citations", "verification"}
JSON_FIELDS = {"plan", "usage", "citations", "verification"}
FINAL = ("succeeded", "stopped", "failed")


class OrchestrationStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self,
        org: UUID,
        kb_id: UUID,
        task: str,
        model: str,
        budgets: dict[str, Any],
        agent_budgets: dict[str, Any],
        options: dict[str, Any],
    ) -> UUID:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """INSERT INTO orchestrations (organization_id, knowledge_base_id, task, model, budgets,
                     agent_budgets, options) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (org, kb_id, task, model, Jsonb(budgets), Jsonb(agent_budgets), Jsonb(options)),
            )
            row = await cur.fetchone()
            assert row is not None
            return UUID(str(row["id"]))

    async def get(self, org: UUID, orchestration_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {COLUMNS} FROM orchestrations WHERE id = %s", (orchestration_id,)
            )
            return await cur.fetchone()

    async def list(self, org: UUID, kb_id: UUID | None, limit: int) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {COLUMNS} FROM orchestrations WHERE (%s::uuid IS NULL OR knowledge_base_id = %s)
                    ORDER BY created_at DESC LIMIT %s""",
                (kb_id, kb_id, limit),
            )
            return list(await cur.fetchall())

    async def update(self, org: UUID, orchestration_id: UUID, **fields: Any) -> None:
        bad = set(fields) - UPDATABLE
        if bad:
            raise ValueError(f"not updatable: {sorted(bad)}")
        sets = ", ".join(f"{k} = %s" for k in fields)
        values = [Jsonb(v) if k in JSON_FIELDS else v for k, v in fields.items()]
        final = ", finished_at = now()" if fields.get("status") in FINAL else ""
        async with self.db.tenant(org) as conn:
            await conn.execute(
                f"UPDATE orchestrations SET {sets}, updated_at = now(){final} WHERE id = %s",
                (*values, orchestration_id),
            )

    async def claim(
        self,
        org: UUID,
        orchestration_id: UUID,
        from_status: tuple[str, ...],
        stale_seconds: int | None = None,
    ) -> bool:
        """Move an orchestration to 'running' only from the given states, so two requests can't both drive it.
        `stale_seconds` lets a 'running' orchestration be taken over only once nobody has touched it for that
        long (the process driving it died)."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """UPDATE orchestrations SET status = 'running', stop_reason = NULL, updated_at = now()
                   WHERE id = %s AND status = ANY(%s)
                     AND (status <> 'running' OR updated_at < now() - make_interval(secs => %s))
                   RETURNING id""",
                (orchestration_id, list(from_status), stale_seconds or 0),
            )
            return await cur.fetchone() is not None

    async def delete(self, org: UUID, orchestration_id: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "DELETE FROM orchestrations WHERE id = %s RETURNING id", (orchestration_id,)
            )
            return await cur.fetchone() is not None
