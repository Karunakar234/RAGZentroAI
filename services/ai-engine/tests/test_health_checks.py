"""Health checks against real or simulated dependencies."""

import asyncio
import os

import httpx
import pytest
from pydantic import SecretStr

from ai_engine.config import Settings
from ai_engine.health import database_check, ollama_check, run_checks

DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")


def ollama_transport(handler_status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if handler_status != 200:
            return httpx.Response(handler_status)
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.13.0"})
        return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}, {"name": "nomic-embed-text"}]})

    return httpx.MockTransport(handler)


def test_ollama_up_reports_version_and_model_count() -> None:
    async def go() -> None:
        async with httpx.AsyncClient(transport=ollama_transport()) as client:
            r = await ollama_check(Settings(), client)()
        assert (
            r.status == "up" and r.details == {"version": "0.13.0", "models_installed": 2} and not r.required
        )

    asyncio.run(go())


def test_ollama_error_reports_type_only() -> None:
    async def go() -> None:
        async with httpx.AsyncClient(transport=ollama_transport(500)) as client:
            r = await ollama_check(Settings(), client)()
        assert r.status == "down" and r.details == {"error": "HTTPStatusError"}

    asyncio.run(go())


def test_ollama_timeout() -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return httpx.Response(200, json={})

    async def go() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
            r = await ollama_check(Settings(health_check_timeout_seconds=0.05), client)()
        assert r.status == "down" and r.details == {"error": "timeout"}

    asyncio.run(go())


def test_database_down_does_not_leak_credentials() -> None:
    settings = Settings(
        database_url=SecretStr("postgresql://user:topsecret@127.0.0.1:1/nope"), health_check_timeout_seconds=2
    )
    r = asyncio.run(database_check(settings)())
    assert r.status == "down" and r.required and "topsecret" not in str(r.details)


@pytest.mark.integration
@pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set")
def test_database_up_with_pgvector() -> None:
    assert DB_URL
    r = asyncio.run(database_check(Settings(database_url=SecretStr(DB_URL)))())
    assert r.status == "up", r.details
    assert str(r.details["pgvector"]).count(".") >= 1
    assert r.details["rls_enforced"] is True, "tests must connect as the non-superuser app role"


ADMIN_URL = os.getenv("RAGZ_TEST_ADMIN_DATABASE_URL")


@pytest.mark.integration
@pytest.mark.skipif(not ADMIN_URL, reason="RAGZ_TEST_ADMIN_DATABASE_URL not set")
def test_superuser_connection_is_flagged_and_refused_in_production() -> None:
    assert ADMIN_URL
    dev = asyncio.run(database_check(Settings(database_url=SecretStr(ADMIN_URL)))())
    assert dev.status == "up" and dev.details["rls_enforced"] is False
    prod = Settings(
        environment="production", database_url=SecretStr(ADMIN_URL), internal_api_token=SecretStr("t" * 40)
    )
    r = asyncio.run(database_check(prod)())
    assert r.status == "down" and "row-level security" in str(r.details["error"])


@pytest.mark.integration
@pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set")
def test_readiness_overall_with_real_db_and_missing_ollama() -> None:
    assert DB_URL

    async def go() -> None:
        settings = Settings(
            database_url=SecretStr(DB_URL),
            ollama_base_url="http://127.0.0.1:1",
            health_check_timeout_seconds=1,
        )
        async with httpx.AsyncClient() as client:
            overall, results = await run_checks([database_check(settings), ollama_check(settings, client)])
        assert overall == "degraded", results

    asyncio.run(go())
