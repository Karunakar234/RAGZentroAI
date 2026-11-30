"""Persistence for the prompt library (V15). Every query runs under RLS via `Database.tenant`."""

from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from ai_engine.db import Database

PROMPT = "p.id, p.name, p.description, p.created_at, p.updated_at"
LATEST = """(SELECT row_to_json(v) FROM (SELECT version, template, variables, note, created_by, created_at
             FROM prompt_versions WHERE prompt_id = p.id ORDER BY version DESC LIMIT 1) v) AS latest"""


class DuplicateName(Exception):
    pass


class PromptStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def list_prompts(self, org: UUID, q: str | None, limit: int) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {PROMPT}, {LATEST} FROM prompts p
                    WHERE (%s::text IS NULL OR p.name ILIKE '%%' || %s || '%%' OR p.description ILIKE '%%' || %s || '%%')
                    ORDER BY p.updated_at DESC LIMIT %s""",
                (q, q, q, limit),
            )
            return list(await cur.fetchall())

    async def get(self, org: UUID, prompt_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {PROMPT}, {LATEST} FROM prompts p WHERE p.id = %s", (prompt_id,)
            )
            return await cur.fetchone()

    async def versions(self, org: UUID, prompt_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT version, template, variables, note, created_by, created_at FROM prompt_versions
                   WHERE prompt_id = %s ORDER BY version DESC""",
                (prompt_id,),
            )
            return list(await cur.fetchall())

    async def version(self, org: UUID, prompt_id: UUID, version: int | None) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT version, template, variables FROM prompt_versions WHERE prompt_id = %s
                     AND (%s::int IS NULL OR version = %s) ORDER BY version DESC LIMIT 1""",
                (prompt_id, version, version),
            )
            return await cur.fetchone()

    async def create(
        self,
        org: UUID,
        name: str,
        description: str | None,
        template: str,
        names: list[str],
        note: str | None,
        actor: str,
    ) -> UUID:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    "INSERT INTO prompts (organization_id, name, description) VALUES (%s, %s, %s) RETURNING id",
                    (org, name, description),
                )
                row = await cur.fetchone()
                assert row is not None
                pid = UUID(str(row["id"]))
                await conn.execute(
                    """INSERT INTO prompt_versions (organization_id, prompt_id, version, template, variables, note, created_by)
                       VALUES (%s, %s, 1, %s, %s, %s, %s)""",
                    (org, pid, template, Jsonb(names), note, actor),
                )
                return pid
        except psycopg.errors.UniqueViolation as exc:
            raise DuplicateName from exc

    async def add_version(
        self, org: UUID, prompt_id: UUID, template: str, names: list[str], note: str | None, actor: str
    ) -> int | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("SELECT id FROM prompts WHERE id = %s FOR UPDATE", (prompt_id,))
            if await cur.fetchone() is None:
                return None
            cur = await conn.execute(
                """INSERT INTO prompt_versions (organization_id, prompt_id, version, template, variables, note, created_by)
                   SELECT %s, %s, coalesce(max(version), 0) + 1, %s, %s, %s, %s FROM prompt_versions WHERE prompt_id = %s
                   RETURNING version""",
                (org, prompt_id, template, Jsonb(names), note, actor, prompt_id),
            )
            row = await cur.fetchone()
            await conn.execute("UPDATE prompts SET updated_at = now() WHERE id = %s", (prompt_id,))
            return int(row["version"]) if row else None

    async def update(self, org: UUID, prompt_id: UUID, name: str | None, description: str | None) -> bool:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    """UPDATE prompts SET name = coalesce(%s, name), description = coalesce(%s, description),
                         updated_at = now() WHERE id = %s RETURNING id""",
                    (name, description, prompt_id),
                )
                return await cur.fetchone() is not None
        except psycopg.errors.UniqueViolation as exc:
            raise DuplicateName from exc

    async def delete(self, org: UUID, prompt_id: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM prompts WHERE id = %s RETURNING id", (prompt_id,))
            return await cur.fetchone() is not None
