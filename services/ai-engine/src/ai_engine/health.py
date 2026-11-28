"""Dependency health checks.

Liveness  = "the process is running" (never touches dependencies).
Readiness = "I can serve traffic": PostgreSQL with pgvector is REQUIRED;
            Ollama is OPTIONAL (cloud providers may be used instead), so an
            unreachable Ollama marks the service `degraded`, not `down`.

Check results never include raw exception messages, URLs or credentials.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

import httpx
import psycopg

from ai_engine.config import Settings

Status = Literal["up", "down"]


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: Status
    required: bool
    latency_ms: float
    details: dict[str, str | int | bool] = field(default_factory=dict)


HealthCheck = Callable[[], Awaitable[CheckResult]]


async def _timed(
    name: str,
    required: bool,
    limit_seconds: float,
    probe: Callable[[], Awaitable[dict[str, str | int | bool]]],
) -> CheckResult:
    start = time.perf_counter()
    try:
        details = await asyncio.wait_for(probe(), timeout=limit_seconds)
        status: Status = "up"
    except TimeoutError:
        details, status = {"error": "timeout"}, "down"
    except Exception as exc:  # report the type only, never the message (may contain secrets)
        details, status = {"error": type(exc).__name__}, "down"
    return CheckResult(name, status, required, round((time.perf_counter() - start) * 1000, 2), details)


def database_check(settings: Settings) -> HealthCheck:
    async def probe() -> dict[str, str | int | bool]:
        conninfo = settings.database_url.get_secret_value()
        async with await psycopg.AsyncConnection.connect(
            conninfo, connect_timeout=max(1, int(settings.health_check_timeout_seconds))
        ) as conn:
            cur = await conn.execute(
                """SELECT (SELECT extversion FROM pg_extension WHERE extname = 'vector'),
                          NOT (r.rolsuper OR r.rolbypassrls)
                   FROM pg_roles r WHERE r.rolname = current_user"""
            )
            row = await cur.fetchone()
            if row is None:
                return {"pgvector": "missing", "rls_enforced": False}
            return {"pgvector": row[0] or "missing", "rls_enforced": bool(row[1])}

    async def check() -> CheckResult:
        result = await _timed("database", True, settings.health_check_timeout_seconds, probe)
        if result.status != "up":
            return result
        if result.details.get("pgvector") == "missing":
            return CheckResult(
                result.name, "down", True, result.latency_ms, {"error": "pgvector extension missing"}
            )
        # A superuser / BYPASSRLS connection silently disables tenant isolation. Never serve
        # production traffic like that; in development, report it so it is visible.
        if result.details.get("rls_enforced") is False and settings.environment == "production":
            return CheckResult(
                result.name,
                "down",
                True,
                result.latency_ms,
                {"error": "database role bypasses row-level security; connect as ragz_app"},
            )
        return result

    return check


def ollama_check(settings: Settings, client: httpx.AsyncClient) -> HealthCheck:
    async def probe() -> dict[str, str | int | bool]:
        version = (await client.get(f"{settings.ollama_base_url}/api/version")).raise_for_status().json()
        tags = (await client.get(f"{settings.ollama_base_url}/api/tags")).raise_for_status().json()
        return {
            "version": str(version.get("version", "unknown")),
            "models_installed": len(tags.get("models", [])),
        }

    async def check() -> CheckResult:
        return await _timed("ollama", False, settings.health_check_timeout_seconds, probe)

    return check


async def run_checks(
    checks: list[HealthCheck],
) -> tuple[Literal["up", "degraded", "down"], list[CheckResult]]:
    results = list(await asyncio.gather(*(c() for c in checks)))  # in parallel
    if any(r.required and r.status == "down" for r in results):
        overall: Literal["up", "degraded", "down"] = "down"
    elif any(r.status == "down" for r in results):
        overall = "degraded"
    else:
        overall = "up"
    return overall, results
