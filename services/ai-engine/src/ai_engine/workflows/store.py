"""Persistence for workflows (V16). Tenant queries run under RLS via `Database.tenant`; the two claim
functions are the only cross-tenant calls (SECURITY DEFINER, like the V4 ingestion worker functions)."""

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from ai_engine.db import Database

WF = "id, name, description, created_at, updated_at"
VERSION = "id, workflow_id, version, state, graph, note, created_by, created_at, published_at"
RUN = """id, workflow_id, version_id, status, trigger, input, output, error, budgets, usage, created_by, attempts,
    created_at, started_at, heartbeat_at, finished_at"""
STEP = "node_id, node_type, status, output, usage, child_kind, child_id, duration_ms, created_at, updated_at"
TRIGGER = "id, workflow_id, kind, cron, input, enabled, next_run_at, last_fired_at, created_at"
FINAL = ("succeeded", "failed", "stopped")


class Duplicate(Exception):
    pass


class WorkflowStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ---------------------------------------------------------------- workflows and versions
    async def create(
        self, org: UUID, name: str, description: str | None, graph: dict[str, Any], actor: str
    ) -> UUID:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    "INSERT INTO workflows (organization_id, name, description) VALUES (%s, %s, %s) RETURNING id",
                    (org, name, description),
                )
                row = await cur.fetchone()
                assert row is not None
                wid = UUID(str(row["id"]))
                await conn.execute(
                    """INSERT INTO workflow_versions (organization_id, workflow_id, version, state, graph, created_by)
                       VALUES (%s, %s, 1, 'draft', %s, %s)""",
                    (org, wid, Jsonb(graph), actor),
                )
                return wid
        except psycopg.errors.UniqueViolation as exc:
            raise Duplicate from exc

    async def list_workflows(self, org: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {WF},
                      (SELECT max(version) FROM workflow_versions v WHERE v.workflow_id = w.id AND v.state = 'published') AS published_version,
                      (SELECT count(*) FROM workflow_triggers t WHERE t.workflow_id = w.id AND t.enabled) AS active_triggers,
                      (SELECT status FROM workflow_runs r WHERE r.workflow_id = w.id ORDER BY created_at DESC LIMIT 1) AS last_status
                    FROM workflows w ORDER BY updated_at DESC LIMIT 200"""
            )
            return list(await cur.fetchall())

    async def get(self, org: UUID, wid: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {WF} FROM workflows WHERE id = %s", (wid,))
            return await cur.fetchone()

    async def update(self, org: UUID, wid: UUID, name: str | None, description: str | None) -> bool:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    """UPDATE workflows SET name = coalesce(%s, name), description = coalesce(%s, description),
                         updated_at = now() WHERE id = %s RETURNING id""",
                    (name, description, wid),
                )
                return await cur.fetchone() is not None
        except psycopg.errors.UniqueViolation as exc:
            raise Duplicate from exc

    async def delete(self, org: UUID, wid: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM workflows WHERE id = %s RETURNING id", (wid,))
            return await cur.fetchone() is not None

    async def versions(self, org: UUID, wid: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {VERSION} FROM workflow_versions WHERE workflow_id = %s ORDER BY version DESC",
                (wid,),
            )
            return list(await cur.fetchall())

    async def version(self, org: UUID, version_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {VERSION} FROM workflow_versions WHERE id = %s", (version_id,))
            return await cur.fetchone()

    async def draft(self, org: UUID, wid: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {VERSION} FROM workflow_versions WHERE workflow_id = %s AND state = 'draft'", (wid,)
            )
            return await cur.fetchone()

    async def latest_published(self, org: UUID, wid: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {VERSION} FROM workflow_versions WHERE workflow_id = %s AND state = 'published'
                    ORDER BY version DESC LIMIT 1""",
                (wid,),
            )
            return await cur.fetchone()

    async def save_draft(
        self, org: UUID, wid: UUID, graph: dict[str, Any], actor: str
    ) -> dict[str, Any] | None:
        """Update the draft, or start a new draft (next version number) after a publish."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("SELECT id FROM workflows WHERE id = %s FOR UPDATE", (wid,))
            if await cur.fetchone() is None:
                return None
            cur = await conn.execute(
                f"""UPDATE workflow_versions SET graph = %s, created_by = %s, created_at = now()
                    WHERE workflow_id = %s AND state = 'draft' RETURNING {VERSION}""",
                (Jsonb(graph), actor, wid),
            )
            row = await cur.fetchone()
            if row is None:
                cur = await conn.execute(
                    f"""INSERT INTO workflow_versions (organization_id, workflow_id, version, state, graph, created_by)
                        SELECT %s, %s, coalesce(max(version), 0) + 1, 'draft', %s, %s FROM workflow_versions
                        WHERE workflow_id = %s RETURNING {VERSION}""",
                    (org, wid, Jsonb(graph), actor, wid),
                )
                row = await cur.fetchone()
            await conn.execute("UPDATE workflows SET updated_at = now() WHERE id = %s", (wid,))
            return row

    async def publish(self, org: UUID, wid: UUID, note: str | None) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""UPDATE workflow_versions SET state = 'published', published_at = now(), note = %s
                    WHERE workflow_id = %s AND state = 'draft' RETURNING {VERSION}""",
                (note, wid),
            )
            return await cur.fetchone()

    # ---------------------------------------------------------------- runs and steps
    async def create_run(
        self,
        org: UUID,
        wid: UUID,
        version_id: UUID,
        trigger: str,
        input_: dict[str, Any],
        budgets: dict[str, Any],
        actor: str,
    ) -> UUID:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """INSERT INTO workflow_runs (organization_id, workflow_id, version_id, trigger, input, budgets, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (org, wid, version_id, trigger, Jsonb(input_), Jsonb(budgets), actor),
            )
            row = await cur.fetchone()
            assert row is not None
            return UUID(str(row["id"]))

    async def run(self, org: UUID, run_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {RUN} FROM workflow_runs WHERE id = %s", (run_id,))
            return await cur.fetchone()

    async def runs(self, org: UUID, wid: UUID | None, limit: int) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {RUN} FROM workflow_runs WHERE (%s::uuid IS NULL OR workflow_id = %s)
                    ORDER BY created_at DESC LIMIT %s""",
                (wid, wid, limit),
            )
            return list(await cur.fetchall())

    async def update_run(self, org: UUID, run_id: UUID, **fields: Any) -> None:
        allowed = {"status", "output", "error", "usage", "heartbeat_at"}
        if set(fields) - allowed:
            raise ValueError("invalid fields")
        sets = ", ".join(f"{k} = %s" for k in fields)
        values = [Jsonb(v) if k in ("output", "usage") else v for k, v in fields.items()]
        final = ", finished_at = now()" if fields.get("status") in FINAL else ""
        async with self.db.tenant(org) as conn:
            await conn.execute(f"UPDATE workflow_runs SET {sets}{final} WHERE id = %s", (*values, run_id))

    async def heartbeat(self, org: UUID, run_id: UUID) -> str | None:
        """Touch the run and return its current status (a human may have stopped it)."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "UPDATE workflow_runs SET heartbeat_at = now() WHERE id = %s RETURNING status", (run_id,)
            )
            row = await cur.fetchone()
            return str(row["status"]) if row else None

    async def set_status_if(self, org: UUID, run_id: UUID, status: str, from_status: tuple[str, ...]) -> bool:
        async with self.db.tenant(org) as conn:
            final = ", finished_at = now()" if status in FINAL else ""
            cur = await conn.execute(
                f"UPDATE workflow_runs SET status = %s{final} WHERE id = %s AND status = ANY(%s) RETURNING id",
                (status, run_id, list(from_status)),
            )
            return await cur.fetchone() is not None

    async def steps(self, org: UUID, run_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {STEP} FROM workflow_run_steps WHERE run_id = %s ORDER BY created_at, node_id",
                (run_id,),
            )
            return list(await cur.fetchall())

    async def save_step(
        self,
        org: UUID,
        run_id: UUID,
        node_id: str,
        node_type: str,
        status: str,
        output: Any,
        usage: dict[str, Any],
        duration_ms: int,
        child_kind: str | None = None,
        child_id: UUID | None = None,
    ) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                """INSERT INTO workflow_run_steps (organization_id, run_id, node_id, node_type, status, output, usage,
                     duration_ms, child_kind, child_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (run_id, node_id) DO UPDATE SET status = EXCLUDED.status, output = EXCLUDED.output,
                     usage = EXCLUDED.usage, duration_ms = workflow_run_steps.duration_ms + EXCLUDED.duration_ms,
                     child_kind = coalesce(EXCLUDED.child_kind, workflow_run_steps.child_kind),
                     child_id = coalesce(EXCLUDED.child_id, workflow_run_steps.child_id), updated_at = now()""",
                (
                    org,
                    run_id,
                    node_id,
                    node_type,
                    status,
                    Jsonb(output),
                    Jsonb(usage),
                    duration_ms,
                    child_kind,
                    child_id,
                ),
            )

    # ---------------------------------------------------------------- approvals
    async def request_approval(self, org: UUID, run_id: UUID, node_id: str, request: dict[str, Any]) -> UUID:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """INSERT INTO workflow_approvals (organization_id, run_id, node_id, request)
                   VALUES (%s, %s, %s, %s) RETURNING id""",
                (org, run_id, node_id, Jsonb(request)),
            )
            row = await cur.fetchone()
            assert row is not None
            await conn.execute(
                "UPDATE workflow_runs SET status = 'awaiting_approval' WHERE id = %s", (run_id,)
            )
            return UUID(str(row["id"]))

    async def approvals(self, org: UUID, run_id: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT id, node_id, request, status, decided_by, created_at, decided_at FROM workflow_approvals
                   WHERE run_id = %s ORDER BY created_at""",
                (run_id,),
            )
            return list(await cur.fetchall())

    async def decide(self, org: UUID, run_id: UUID, approval_id: UUID, approve: bool, actor: str) -> bool:
        """Record the decision and queue the run so the executor continues it (exactly once)."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """UPDATE workflow_approvals SET status = %s, decided_by = %s, decided_at = now()
                   WHERE id = %s AND run_id = %s AND status = 'pending' RETURNING id""",
                ("approved" if approve else "denied", actor, approval_id, run_id),
            )
            if await cur.fetchone() is None:
                return False
            await conn.execute(
                "UPDATE workflow_runs SET status = 'queued' WHERE id = %s AND status = 'awaiting_approval'",
                (run_id,),
            )
            return True

    # ---------------------------------------------------------------- triggers
    async def add_trigger(
        self,
        org: UUID,
        wid: UUID,
        kind: str,
        cron: str | None,
        input_: dict[str, Any],
        ciphertext: bytes | None,
        nonce: bytes | None,
        next_run_at: datetime | None,
    ) -> dict[str, Any]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""INSERT INTO workflow_triggers (organization_id, workflow_id, kind, cron, input, secret_ciphertext,
                      secret_nonce, next_run_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {TRIGGER}""",
                (org, wid, kind, cron, Jsonb(input_), ciphertext, nonce, next_run_at),
            )
            row = await cur.fetchone()
            assert row is not None
            return row

    async def triggers(self, org: UUID, wid: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {TRIGGER} FROM workflow_triggers WHERE workflow_id = %s ORDER BY created_at", (wid,)
            )
            return list(await cur.fetchall())

    async def trigger(self, org: UUID, trigger_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {TRIGGER}, secret_ciphertext, secret_nonce FROM workflow_triggers WHERE id = %s",
                (trigger_id,),
            )
            return await cur.fetchone()

    async def set_trigger(self, org: UUID, trigger_id: UUID, **fields: Any) -> bool:
        allowed = {"enabled", "next_run_at", "last_fired_at"}
        if not fields or set(fields) - allowed:
            raise ValueError("invalid fields")
        sets = ", ".join(f"{k} = %s" for k in fields)
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"UPDATE workflow_triggers SET {sets} WHERE id = %s RETURNING id",
                (*fields.values(), trigger_id),
            )
            return await cur.fetchone() is not None

    async def delete_trigger(self, org: UUID, trigger_id: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "DELETE FROM workflow_triggers WHERE id = %s RETURNING id", (trigger_id,)
            )
            return await cur.fetchone() is not None

    async def remember_delivery(self, org: UUID, trigger_id: UUID, signature_hash: bytes) -> bool:
        """False if this exact signature was already accepted (a replay). Old entries are pruned."""
        async with self.db.tenant(org) as conn:
            await conn.execute(
                "DELETE FROM webhook_deliveries WHERE trigger_id = %s AND received_at < now() - interval '1 hour'",
                (trigger_id,),
            )
            cur = await conn.execute(
                """INSERT INTO webhook_deliveries (organization_id, trigger_id, signature_hash) VALUES (%s, %s, %s)
                   ON CONFLICT DO NOTHING RETURNING trigger_id""",
                (org, trigger_id, signature_hash),
            )
            return await cur.fetchone() is not None

    # ---------------------------------------------------------------- background (cross-tenant claims)
    async def claim_run(self, stale_seconds: int) -> tuple[UUID, UUID] | None:
        async with self.db.pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT * FROM claim_workflow_run(make_interval(secs => %s))", (stale_seconds,)
            )
            row = await cur.fetchone()
            return (UUID(str(row["organization_id"])), UUID(str(row["run_id"]))) if row else None

    async def claim_schedules(self, limit: int) -> list[tuple[UUID, UUID]]:
        async with self.db.pool.connection() as conn, conn.transaction():
            cur = await conn.execute("SELECT * FROM claim_due_workflow_schedules(%s)", (limit,))
            return [
                (UUID(str(r["organization_id"])), UUID(str(r["trigger_id"]))) for r in await cur.fetchall()
            ]
