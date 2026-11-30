"""Persistence for evaluations (V17). Tenant queries run under RLS via `Database.tenant`; the two claim
functions are the only cross-tenant calls (SECURITY DEFINER, ids only)."""

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from ai_engine.db import Database

DATASET = "id, name, description, knowledge_base_id, created_at, updated_at"
VERSION = "id, dataset_id, version, cases, note, created_by, created_at"
EXPERIMENT = """id, dataset_version_id, gate_id, name, configs, judge_model, budgets, status, summary, error, attempts,
    created_by, created_at, started_at, heartbeat_at, finished_at"""
RESULT = "config_index, case_index, status, output, metrics, usage, latency_ms, created_at"
PROMOTION = """id, knowledge_base_id, experiment_id, config_index, settings, previous, status, reason, requested_by,
    decided_by, decided_at, rolled_back_by, rolled_back_at, created_at"""
GATE = """id, dataset_id, name, config, judge_model, thresholds, cron, next_run_at, enabled, last_experiment_id,
    created_by, created_at"""
FINAL = ("completed", "failed", "stopped")
# knowledge-base columns a promotion may change (retrieval settings; no re-indexing needed)
KB_SETTINGS = ("retrieval_strategy", "vector_weight", "keyword_weight", "rerank_model", "rerank_method")


class Duplicate(Exception):
    pass


class InvalidSettings(Exception):
    pass


class EvalStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ---------------------------------------------------------------- datasets and versions
    async def create_dataset(
        self,
        org: UUID,
        name: str,
        description: str | None,
        kb_id: UUID | None,
        cases: list[dict[str, Any]],
        actor: str,
    ) -> UUID:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    """INSERT INTO eval_datasets (organization_id, name, description, knowledge_base_id)
                       VALUES (%s, %s, %s, %s) RETURNING id""",
                    (org, name, description, kb_id),
                )
                row = await cur.fetchone()
                assert row is not None
                did = UUID(str(row["id"]))
                await conn.execute(
                    """INSERT INTO eval_dataset_versions (organization_id, dataset_id, version, cases, created_by)
                       VALUES (%s, %s, 1, %s, %s)""",
                    (org, did, Jsonb(cases), actor),
                )
                return did
        except psycopg.errors.UniqueViolation as exc:
            raise Duplicate from exc

    async def datasets(self, org: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {DATASET},
                      (SELECT max(version) FROM eval_dataset_versions v WHERE v.dataset_id = d.id) AS latest_version,
                      (SELECT jsonb_array_length(cases) FROM eval_dataset_versions v WHERE v.dataset_id = d.id
                        ORDER BY version DESC LIMIT 1) AS cases
                    FROM eval_datasets d ORDER BY updated_at DESC LIMIT 200"""
            )
            return list(await cur.fetchall())

    async def dataset(self, org: UUID, did: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {DATASET} FROM eval_datasets WHERE id = %s", (did,))
            return await cur.fetchone()

    async def update_dataset(self, org: UUID, did: UUID, name: str | None, description: str | None) -> bool:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    """UPDATE eval_datasets SET name = coalesce(%s, name), description = coalesce(%s, description),
                         updated_at = now() WHERE id = %s RETURNING id""",
                    (name, description, did),
                )
                return await cur.fetchone() is not None
        except psycopg.errors.UniqueViolation as exc:
            raise Duplicate from exc

    async def delete_dataset(self, org: UUID, did: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM eval_datasets WHERE id = %s RETURNING id", (did,))
            return await cur.fetchone() is not None

    async def add_version(
        self, org: UUID, did: UUID, cases: list[dict[str, Any]], note: str | None, actor: str
    ) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("SELECT id FROM eval_datasets WHERE id = %s FOR UPDATE", (did,))
            if await cur.fetchone() is None:
                return None
            cur = await conn.execute(
                f"""INSERT INTO eval_dataset_versions (organization_id, dataset_id, version, cases, note, created_by)
                    VALUES (%s, %s, (SELECT coalesce(max(version), 0) + 1 FROM eval_dataset_versions WHERE dataset_id = %s),
                            %s, %s, %s)
                    RETURNING {VERSION}""",
                (org, did, did, Jsonb(cases), note, actor),
            )
            await conn.execute("UPDATE eval_datasets SET updated_at = now() WHERE id = %s", (did,))
            return await cur.fetchone()

    async def versions(self, org: UUID, did: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT id, dataset_id, version, jsonb_array_length(cases) AS cases, note, created_by, created_at
                   FROM eval_dataset_versions WHERE dataset_id = %s ORDER BY version DESC""",
                (did,),
            )
            return list(await cur.fetchall())

    async def version(self, org: UUID, did: UUID, version: int | None = None) -> dict[str, Any] | None:
        """A given version, or the latest."""
        async with self.db.tenant(org) as conn:
            if version is None:
                cur = await conn.execute(
                    f"SELECT {VERSION} FROM eval_dataset_versions WHERE dataset_id = %s ORDER BY version DESC LIMIT 1",
                    (did,),
                )
            else:
                cur = await conn.execute(
                    f"SELECT {VERSION} FROM eval_dataset_versions WHERE dataset_id = %s AND version = %s",
                    (did, version),
                )
            return await cur.fetchone()

    async def version_by_id(self, org: UUID, vid: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {VERSION} FROM eval_dataset_versions WHERE id = %s", (vid,))
            return await cur.fetchone()

    # ---------------------------------------------------------------- experiments and results
    async def create_experiment(
        self,
        org: UUID,
        version_id: UUID,
        name: str,
        configs: list[dict[str, Any]],
        judge_model: str | None,
        budgets: dict[str, Any],
        actor: str,
        gate_id: UUID | None = None,
    ) -> dict[str, Any]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""INSERT INTO eval_experiments (organization_id, dataset_version_id, gate_id, name, configs,
                      judge_model, budgets, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {EXPERIMENT}""",
                (org, version_id, gate_id, name, Jsonb(configs), judge_model, Jsonb(budgets), actor),
            )
            row = await cur.fetchone()
            assert row is not None
            return row

    async def experiments(self, org: UUID, dataset_id: UUID | None = None) -> list[dict[str, Any]]:
        where = "WHERE v.dataset_id = %s" if dataset_id else ""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT e.id, e.name, e.status, e.created_at, e.finished_at, e.gate_id, e.summary,
                      jsonb_array_length(e.configs) AS configs, v.dataset_id, v.version AS dataset_version,
                      d.name AS dataset_name
                    FROM eval_experiments e
                    JOIN eval_dataset_versions v ON v.id = e.dataset_version_id
                    JOIN eval_datasets d ON d.id = v.dataset_id
                    {where} ORDER BY e.created_at DESC LIMIT 100""",
                (dataset_id,) if dataset_id else (),
            )
            return list(await cur.fetchall())

    async def experiment(self, org: UUID, eid: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {", ".join("e." + c.strip() for c in EXPERIMENT.split(","))},
                      v.dataset_id, v.version AS dataset_version, d.name AS dataset_name
                    FROM eval_experiments e
                    JOIN eval_dataset_versions v ON v.id = e.dataset_version_id
                    JOIN eval_datasets d ON d.id = v.dataset_id
                    WHERE e.id = %s""",
                (eid,),
            )
            return await cur.fetchone()

    async def update_experiment(self, org: UUID, eid: UUID, **fields: Any) -> None:
        allowed = {"status", "summary", "error"}
        if set(fields) - allowed:
            raise ValueError("invalid fields")
        sets = ", ".join(f"{k} = %s" for k in fields)
        values = [Jsonb(v) if k == "summary" else v for k, v in fields.items()]
        final = ", finished_at = now()" if fields.get("status") in FINAL else ""
        async with self.db.tenant(org) as conn:
            await conn.execute(
                f"UPDATE eval_experiments SET {sets}{final} WHERE id = %s",
                (*values, eid),
            )

    async def set_status_if(self, org: UUID, eid: UUID, status: str, from_status: tuple[str, ...]) -> bool:
        final = ", finished_at = now()" if status in FINAL else ""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"UPDATE eval_experiments SET status = %s{final} WHERE id = %s AND status = ANY(%s) RETURNING id",
                (status, eid, list(from_status)),
            )
            return await cur.fetchone() is not None

    async def heartbeat(self, org: UUID, eid: UUID) -> str | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "UPDATE eval_experiments SET heartbeat_at = now() WHERE id = %s RETURNING status", (eid,)
            )
            row = await cur.fetchone()
            return str(row["status"]) if row else None

    async def status(self, org: UUID, eid: UUID) -> str | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("SELECT status FROM eval_experiments WHERE id = %s", (eid,))
            row = await cur.fetchone()
            return str(row["status"]) if row else None

    async def results(self, org: UUID, eid: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {RESULT} FROM eval_results WHERE experiment_id = %s ORDER BY config_index, case_index",
                (eid,),
            )
            return list(await cur.fetchall())

    async def save_result(
        self,
        org: UUID,
        eid: UUID,
        config_index: int,
        case_index: int,
        status: str,
        output: dict[str, Any],
        metrics: dict[str, Any],
        usage: dict[str, Any],
        latency_ms: int,
    ) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                """INSERT INTO eval_results (organization_id, experiment_id, config_index, case_index, status, output,
                     metrics, usage, latency_ms)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (experiment_id, config_index, case_index) DO NOTHING""",
                (
                    org,
                    eid,
                    config_index,
                    case_index,
                    status,
                    Jsonb(output),
                    Jsonb(metrics),
                    Jsonb(usage),
                    max(0, latency_ms),
                ),
            )

    async def claim_experiment(self, stale_seconds: int) -> tuple[UUID, UUID] | None:
        async with self.db.pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT * FROM claim_eval_experiment(make_interval(secs => %s))", (stale_seconds,)
            )
            row = await cur.fetchone()
            return (UUID(str(row["organization_id"])), UUID(str(row["experiment_id"]))) if row else None

    # ---------------------------------------------------------------- knowledge bases
    async def knowledge_base(self, org: UUID, kb_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT id, name, answer_defaults, {', '.join(KB_SETTINGS)} FROM knowledge_bases WHERE id = %s",
                (kb_id,),
            )
            return await cur.fetchone()

    # ---------------------------------------------------------------- promotions
    async def request_promotion(
        self,
        org: UUID,
        kb_id: UUID,
        eid: UUID,
        config_index: int,
        settings: dict[str, Any],
        reason: str | None,
        actor: str,
    ) -> dict[str, Any]:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    f"""INSERT INTO eval_promotions (organization_id, knowledge_base_id, experiment_id, config_index,
                          settings, reason, requested_by)
                        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING {PROMOTION}""",
                    (org, kb_id, eid, config_index, Jsonb(settings), reason, actor),
                )
                row = await cur.fetchone()
                assert row is not None
                return row
        except psycopg.errors.UniqueViolation as exc:
            raise Duplicate from exc

    async def promotions(self, org: UUID, kb_id: UUID | None = None) -> list[dict[str, Any]]:
        where = "WHERE p.knowledge_base_id = %s" if kb_id else ""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {", ".join("p." + c.strip() for c in PROMOTION.split(","))}, k.name AS knowledge_base_name
                    FROM eval_promotions p JOIN knowledge_bases k ON k.id = p.knowledge_base_id
                    {where} ORDER BY p.created_at DESC LIMIT 100""",
                (kb_id,) if kb_id else (),
            )
            return list(await cur.fetchall())

    async def promotion(self, org: UUID, pid: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {PROMOTION} FROM eval_promotions WHERE id = %s", (pid,))
            return await cur.fetchone()

    @staticmethod
    async def _apply(conn: Any, kb_id: UUID, settings: dict[str, Any]) -> dict[str, Any]:
        """Write the settings to the knowledge base and return what they replaced."""
        cur = await conn.execute(
            f"SELECT answer_defaults, {', '.join(KB_SETTINGS)} FROM knowledge_bases WHERE id = %s FOR UPDATE",
            (kb_id,),
        )
        before = await cur.fetchone()
        if before is None:
            raise InvalidSettings("the knowledge base no longer exists")
        retrieval = {k: v for k, v in (settings.get("retrieval") or {}).items() if k in KB_SETTINGS}
        previous = {
            "retrieval": {k: before[k] for k in retrieval},
            "answer_defaults": before["answer_defaults"] or {},
        }
        sets = [f"{k} = %s" for k in retrieval]
        values: list[Any] = list(retrieval.values())
        if "answer_defaults" in settings:
            sets.append("answer_defaults = %s")
            values.append(Jsonb(settings["answer_defaults"]))
        if sets:
            try:
                async with conn.transaction():
                    await conn.execute(
                        f"UPDATE knowledge_bases SET {', '.join(sets)}, updated_at = now() WHERE id = %s",
                        (*values, kb_id),
                    )
            except psycopg.errors.IntegrityError as exc:
                raise InvalidSettings(
                    "these settings are inconsistent with the knowledge base (for example hybrid_rerank "
                    "without a rerank model)"
                ) from exc
        return previous

    async def decide_promotion(
        self, org: UUID, pid: UUID, approve: bool, actor: str
    ) -> dict[str, Any] | None:
        """Approve (apply the settings, remembering the previous ones) or deny a pending promotion."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {PROMOTION} FROM eval_promotions WHERE id = %s AND status = 'pending' FOR UPDATE",
                (pid,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            previous = None
            if approve:
                previous = await self._apply(conn, row["knowledge_base_id"], row["settings"])
            cur = await conn.execute(
                f"""UPDATE eval_promotions SET status = %s, previous = %s, decided_by = %s, decided_at = now()
                    WHERE id = %s RETURNING {PROMOTION}""",
                ("approved" if approve else "denied", Jsonb(previous) if previous else None, actor, pid),
            )
            return await cur.fetchone()

    async def rollback_promotion(self, org: UUID, pid: UUID, actor: str) -> dict[str, Any] | str | None:
        """Restore the settings an approved promotion replaced. Only the knowledge base's most recent approved
        promotion can be rolled back (older ones would overwrite later changes). Returns the row, None (not
        found) or "not_latest"."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"SELECT {PROMOTION} FROM eval_promotions WHERE id = %s AND status = 'approved' FOR UPDATE",
                (pid,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            cur = await conn.execute(
                """SELECT id FROM eval_promotions WHERE knowledge_base_id = %s AND status = 'approved'
                   ORDER BY decided_at DESC LIMIT 1""",
                (row["knowledge_base_id"],),
            )
            latest = await cur.fetchone()
            if latest is None or latest["id"] != row["id"]:
                return "not_latest"
            await self._apply(conn, row["knowledge_base_id"], row["previous"] or {})
            cur = await conn.execute(
                f"""UPDATE eval_promotions SET status = 'rolled_back', rolled_back_by = %s, rolled_back_at = now()
                    WHERE id = %s RETURNING {PROMOTION}""",
                (actor, pid),
            )
            return await cur.fetchone()

    # ---------------------------------------------------------------- gates
    async def create_gate(
        self,
        org: UUID,
        did: UUID,
        name: str,
        config: dict[str, Any],
        judge_model: str | None,
        thresholds: dict[str, float],
        cron: str | None,
        next_run_at: datetime | None,
        actor: str,
    ) -> dict[str, Any]:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    f"""INSERT INTO eval_gates (organization_id, dataset_id, name, config, judge_model, thresholds,
                          cron, next_run_at, created_by)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING {GATE}""",
                    (org, did, name, Jsonb(config), judge_model, Jsonb(thresholds), cron, next_run_at, actor),
                )
                row = await cur.fetchone()
                assert row is not None
                return row
        except psycopg.errors.UniqueViolation as exc:
            raise Duplicate from exc

    async def gates(self, org: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {", ".join("g." + c.strip() for c in GATE.split(","))}, d.name AS dataset_name,
                      e.status AS last_status, e.summary -> 'gate' AS last_verdict
                    FROM eval_gates g JOIN eval_datasets d ON d.id = g.dataset_id
                    LEFT JOIN eval_experiments e ON e.id = g.last_experiment_id
                    ORDER BY g.created_at DESC LIMIT 100"""
            )
            return list(await cur.fetchall())

    async def gate(self, org: UUID, gid: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {GATE} FROM eval_gates WHERE id = %s", (gid,))
            return await cur.fetchone()

    async def update_gate(self, org: UUID, gid: UUID, **fields: Any) -> dict[str, Any] | None:
        allowed = {"enabled", "thresholds", "cron", "next_run_at", "last_experiment_id"}
        if set(fields) - allowed or not fields:
            raise ValueError("invalid fields")
        sets = ", ".join(f"{k} = %s" for k in fields)
        values = [Jsonb(v) if k == "thresholds" else v for k, v in fields.items()]
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"UPDATE eval_gates SET {sets} WHERE id = %s RETURNING {GATE}",
                (*values, gid),
            )
            return await cur.fetchone()

    async def delete_gate(self, org: UUID, gid: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM eval_gates WHERE id = %s RETURNING id", (gid,))
            return await cur.fetchone() is not None

    async def claim_gates(self, limit: int) -> list[tuple[UUID, UUID]]:
        async with self.db.pool.connection() as conn, conn.transaction():
            cur = await conn.execute("SELECT * FROM claim_due_eval_gates(%s)", (limit,))
            return [(UUID(str(r["organization_id"])), UUID(str(r["gate_id"]))) for r in await cur.fetchall()]
