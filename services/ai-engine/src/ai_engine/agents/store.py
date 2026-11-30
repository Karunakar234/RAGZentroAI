"""Tenant-scoped persistence for agent runs, steps and approvals (V8)."""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from ai_engine.db import Database

RUN_COLUMNS = """id, knowledge_base_id, question, model, status, stop_reason, budgets, usage, options, answer,
    citations,    verification, created_at, updated_at, finished_at, orchestration_id, step_index, role"""


class AgentStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create_run(
        self,
        org: UUID,
        kb_id: UUID,
        question: str,
        model: str,
        budgets: dict[str, Any],
        options: dict[str, Any],
        orchestration_id: UUID | None = None,
        step_index: int | None = None,
        role: str | None = None,
    ) -> UUID:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """INSERT INTO agent_runs (organization_id, knowledge_base_id, question, model, budgets, options,
                     orchestration_id, step_index, role)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (
                    org,
                    kb_id,
                    question,
                    model,
                    Jsonb(budgets),
                    Jsonb(options),
                    orchestration_id,
                    step_index,
                    role,
                ),
            )
            row = await cur.fetchone()
            assert row is not None
            return UUID(str(row["id"]))

    async def update_run(self, org: UUID, run_id: UUID, **fields: Any) -> None:
        allowed = {"status", "stop_reason", "usage", "answer", "citations", "verification"}
        sets, values = [], []
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(k)
            sets.append(f"{k} = %s")
            values.append(Jsonb(v) if k in ("usage", "citations", "verification") and v is not None else v)
        finished = (
            ", finished_at = now()" if fields.get("status") in ("succeeded", "stopped", "failed") else ""
        )
        async with self.db.tenant(org) as conn:
            await conn.execute(
                f"UPDATE agent_runs SET {', '.join(sets)}, updated_at = now(){finished} WHERE id = %s",  # noqa: S608
                (*values, run_id),
            )

    async def add_step(
        self,
        org: UUID,
        run_id: UUID,
        step_no: int,
        *,
        kind: str,
        status: str,
        note: str | None = None,
        tool: str | None = None,
        input: dict[str, Any] | None = None,
        output_summary: str | None = None,
        evidence: list[dict[str, Any]] | None = None,
        duration_ms: int = 0,
    ) -> UUID:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """INSERT INTO agent_steps
                     (organization_id, run_id, step_no, kind, note, tool, input, output_summary,
                     evidence, status, duration_ms)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (
                    org,
                    run_id,
                    step_no,
                    kind,
                    (note or "")[:1000] or None,
                    tool,
                    Jsonb(input) if input is not None else None,
                    (output_summary or "")[:8000] or None,
                    Jsonb(evidence or []),
                    status,
                    duration_ms,
                ),
            )
            row = await cur.fetchone()
            assert row is not None
            return UUID(str(row["id"]))

    async def update_step(
        self,
        org: UUID,
        step_id: UUID,
        *,
        status: str,
        output_summary: str | None = None,
        evidence: list[dict[str, Any]] | None = None,
    ) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                """UPDATE agent_steps SET status = %s, output_summary = coalesce(%s, output_summary),
                     evidence = coalesce(%s, evidence) WHERE id = %s""",
                (status, output_summary, Jsonb(evidence) if evidence is not None else None, step_id),
            )

    async def get_run(self, org: UUID, run_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {RUN_COLUMNS} FROM agent_runs WHERE id = %s", (run_id,))  # noqa: S608
            return await cur.fetchone()

    async def steps(self, org: UUID, run_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT id, step_no, kind, note, tool, input, output_summary, evidence, status, duration_ms,
                          created_at
                   FROM agent_steps WHERE run_id = %s ORDER BY step_no""",
                (run_id,),
            )
            return list(await cur.fetchall())

    async def list_runs(self, org: UUID, kb_id: UUID | None, limit: int) -> list[dict[str, Any]]:
        where, params = ("WHERE knowledge_base_id = %s", [kb_id]) if kb_id else ("", [])
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT id, knowledge_base_id, question, model, status, stop_reason, usage, created_at,
                           finished_at
                    FROM agent_runs {where} ORDER BY created_at DESC LIMIT %s""",  # noqa: S608
                (*params, limit),
            )
            return list(await cur.fetchall())

    async def delete_run(self, org: UUID, run_id: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM agent_runs WHERE id = %s", (run_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------ approvals
    async def request_approval(
        self, org: UUID, run_id: UUID, step_id: UUID, tool: str, input: dict[str, Any]
    ) -> UUID:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """INSERT INTO agent_approvals (organization_id, run_id, step_id, tool, input)
                   VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                (org, run_id, step_id, tool, Jsonb(input)),
            )
            row = await cur.fetchone()
            assert row is not None
            return UUID(str(row["id"]))

    async def pending_approval(self, org: UUID, run_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT id, step_id, tool, input, status, created_at FROM agent_approvals WHERE run_id = %s "
                "AND status = 'pending'",
                (run_id,),
            )
            return await cur.fetchone()

    async def decide(
        self, org: UUID, approval_id: UUID, approve: bool, decided_by: str
    ) -> dict[str, Any] | None:
        """Atomically decide a pending approval; returns it, or None if it is not pending (or not ours)."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """UPDATE agent_approvals SET status = %s, decided_by = %s, decided_at = now()
                   WHERE id = %s AND status = 'pending' RETURNING id, run_id, step_id, tool, input, status""",
                ("approved" if approve else "denied", decided_by, approval_id),
            )
            return await cur.fetchone()

    async def approvals(self, org: UUID, run_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT id, step_id, tool, input, status, decided_by, created_at, decided_at
                   FROM agent_approvals
                   WHERE run_id = %s ORDER BY created_at""",
                (run_id,),
            )
            return list(await cur.fetchall())

    async def orchestration_runs(self, org: UUID, orchestration_id: UUID) -> list[dict[str, Any]]:
        """The specialist runs of one orchestration, in plan order (a re-run step lists its latest run last)."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {RUN_COLUMNS} FROM agent_runs WHERE orchestration_id = %s
                    ORDER BY step_index, created_at""",  # noqa: S608
                (orchestration_id,),
            )
            return list(await cur.fetchall())
