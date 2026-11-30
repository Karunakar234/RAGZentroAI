"""Persistence for provider configurations and usage records (PostgreSQL, tenant-scoped)."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from ai_engine.db import Database
from ai_engine.llm.providers.base import ProviderKind


@dataclass(frozen=True)
class ProviderRecord:
    id: UUID
    name: str
    kind: ProviderKind
    base_url: str
    api_key_ciphertext: bytes | None
    api_key_nonce: bytes | None
    api_key_hint: str | None
    enabled: bool
    pricing: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class UsageRecord:
    provider: str
    model: str
    operation: str  # chat | embedding
    status: str  # success | error | cancelled
    prompt_tokens: int = 0
    completion_tokens: int = 0
    tokens_estimated: bool = False
    cost_usd: Decimal | None = None
    latency_ms: int | None = None
    fallback_from: str | None = None
    error_type: str | None = None
    correlation_id: str | None = None


class DuplicateProvider(Exception):
    pass


class ProviderStore(Protocol):
    async def list(self, org: UUID) -> list[ProviderRecord]: ...
    async def create(
        self,
        org: UUID,
        *,
        name: str,
        kind: ProviderKind,
        base_url: str,
        ciphertext: bytes | None,
        nonce: bytes | None,
        hint: str | None,
        pricing: dict[str, Any],
    ) -> ProviderRecord: ...
    async def delete(self, org: UUID, provider_id: UUID) -> bool: ...
    async def update(self, org: UUID, provider_id: UUID, fields: dict[str, Any]) -> ProviderRecord | None: ...


UPDATABLE = {"base_url", "enabled", "pricing", "api_key_ciphertext", "api_key_nonce", "api_key_hint"}


class UsageSink(Protocol):
    async def record(self, org: UUID, record: UsageRecord) -> None: ...
    async def summary(self, org: UUID, days: int) -> list[dict[str, Any]]: ...


_COLUMNS = (
    "id, name, kind, base_url, api_key_ciphertext, api_key_nonce, api_key_hint, enabled, pricing, created_at"
)


def _record(row: dict[str, Any]) -> ProviderRecord:
    return ProviderRecord(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        base_url=row["base_url"],
        api_key_ciphertext=bytes(row["api_key_ciphertext"])
        if row["api_key_ciphertext"] is not None
        else None,
        api_key_nonce=bytes(row["api_key_nonce"]) if row["api_key_nonce"] is not None else None,
        api_key_hint=row["api_key_hint"],
        enabled=row["enabled"],
        pricing=row["pricing"] or {},
        created_at=row["created_at"],
    )


class PgProviderStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def list(self, org: UUID) -> list[ProviderRecord]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {_COLUMNS} FROM model_providers ORDER BY name")  # noqa: S608
            return [_record(r) for r in await cur.fetchall()]

    async def create(
        self,
        org: UUID,
        *,
        name: str,
        kind: ProviderKind,
        base_url: str,
        ciphertext: bytes | None,
        nonce: bytes | None,
        hint: str | None,
        pricing: dict[str, Any],
    ) -> ProviderRecord:
        try:
            async with self.db.tenant(org) as conn:
                cur = await conn.execute(
                    f"""INSERT INTO model_providers
                          (organization_id, name, kind, base_url,
                           api_key_ciphertext, api_key_nonce, api_key_hint, pricing)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {_COLUMNS}""",  # noqa: S608
                    (org, name, kind, base_url, ciphertext, nonce, hint, Jsonb(pricing)),
                )
                row = await cur.fetchone()
        except UniqueViolation as exc:
            raise DuplicateProvider(name) from exc
        assert row is not None
        return _record(row)

    async def delete(self, org: UUID, provider_id: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM model_providers WHERE id = %s", (provider_id,))
            return cur.rowcount > 0

    async def update(self, org: UUID, provider_id: UUID, fields: dict[str, Any]) -> ProviderRecord | None:
        """Change the given columns (names from UPDATABLE only); the name and kind never change."""
        if not fields or set(fields) - UPDATABLE:
            raise ValueError("invalid fields")
        sets = ", ".join(f"{k} = %s" for k in fields)
        values = [Jsonb(v) if k == "pricing" else v for k, v in fields.items()]
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"UPDATE model_providers SET {sets}, updated_at = now() WHERE id = %s RETURNING {_COLUMNS}",  # noqa: S608
                (*values, provider_id),
            )
            row = await cur.fetchone()
        return _record(row) if row else None


class PgUsageSink:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def record(self, org: UUID, r: UsageRecord) -> None:
        async with self.db.tenant(org) as conn:
            await conn.execute(
                """INSERT INTO model_usage (organization_id, provider, model, operation, status,
                     prompt_tokens, completion_tokens, tokens_estimated, cost_usd, latency_ms,
                     fallback_from, error_type, correlation_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    org,
                    r.provider,
                    r.model,
                    r.operation,
                    r.status,
                    r.prompt_tokens,
                    r.completion_tokens,
                    r.tokens_estimated,
                    r.cost_usd,
                    r.latency_ms,
                    r.fallback_from,
                    r.error_type,
                    r.correlation_id,
                ),
            )

    async def summary(self, org: UUID, days: int) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                """SELECT provider, model, operation,
                          count(*)                                        AS requests,
                          count(*) FILTER (WHERE status = 'error')        AS errors,
                          count(*) FILTER (WHERE status = 'cancelled')    AS cancelled,
                          coalesce(sum(prompt_tokens), 0)                 AS prompt_tokens,
                          coalesce(sum(completion_tokens), 0)             AS completion_tokens,
                          bool_or(tokens_estimated)                       AS tokens_estimated,
                          sum(cost_usd)                                   AS cost_usd,
                          bool_or(cost_usd IS NULL AND status = 'success') AS cost_incomplete,
                          round(avg(latency_ms) FILTER (WHERE status = 'success')) AS avg_latency_ms
                   FROM model_usage
                   WHERE created_at >= now() - make_interval(days => %s)
                   GROUP BY provider, model, operation
                   ORDER BY requests DESC""",
                (days,),
            )
            return list(await cur.fetchall())
