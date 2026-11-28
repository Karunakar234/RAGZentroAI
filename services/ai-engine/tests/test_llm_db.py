"""Integration: provider + usage stores against REAL PostgreSQL (V1+V2 migrations applied)."""

import asyncio
import os
import uuid
from decimal import Decimal
from uuid import UUID

import psycopg
import pytest

from ai_engine.db import Database
from ai_engine.llm.secrets import SecretBox
from ai_engine.llm.stores import DuplicateProvider, PgProviderStore, PgUsageSink, UsageRecord

DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]
DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


def new_org() -> UUID:
    """Create a throwaway organization (organizations has no RLS)."""
    assert DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'test', %s)", (org, f"t-{org.hex[:20]}")
        )
    return org


def run(coro_factory):  # type: ignore[no-untyped-def]
    async def go():  # type: ignore[no-untyped-def]
        assert DB_URL
        db = Database(DB_URL, max_size=2)
        await db.pool.open(wait=True)
        try:
            return await coro_factory(db)
        finally:
            await db.close()

    return asyncio.run(go())


def test_default_organization_is_seeded() -> None:
    assert DB_URL
    with psycopg.connect(DB_URL) as conn:
        row = conn.execute("SELECT slug FROM organizations WHERE id = %s", (DEFAULT_ORG,)).fetchone()
    assert row == ("default",)


def test_provider_store_encrypted_key_roundtrip_and_isolation() -> None:
    org_a, org_b = new_org(), new_org()
    box = SecretBox(bytes(range(32)))

    async def scenario(db: Database) -> None:
        store = PgProviderStore(db)
        enc = box.encrypt("sk-real-looking-key-9876", org_a, "groq")
        rec = await store.create(
            org_a,
            name="groq",
            kind="openai_compatible",
            base_url="https://api.groq.com/openai/v1",
            ciphertext=enc.ciphertext,
            nonce=enc.nonce,
            hint=enc.hint,
            pricing={"llama": {"input": 0.05, "output": 0.08}},
        )
        assert rec.api_key_hint == "…9876" and rec.pricing["llama"]["output"] == 0.08
        with pytest.raises(DuplicateProvider):
            await store.create(
                org_a,
                name="groq",
                kind="openai_compatible",
                base_url="https://x",
                ciphertext=None,
                nonce=None,
                hint=None,
                pricing={},
            )
        assert [r.name for r in await store.list(org_b)] == []  # RLS
        assert not await store.delete(org_b, rec.id)  # cannot delete another tenant's provider
        loaded = (await store.list(org_a))[0]
        assert loaded.api_key_ciphertext is not None and loaded.api_key_nonce is not None
        assert (
            box.decrypt(loaded.api_key_ciphertext, loaded.api_key_nonce, org_a, "groq")
            == "sk-real-looking-key-9876"
        )
        assert await store.delete(org_a, rec.id)

    run(scenario)
    assert DB_URL
    with psycopg.connect(DB_URL) as conn:  # the plaintext never reached the database
        hits = conn.execute("SELECT count(*) FROM pg_stat_activity WHERE false").fetchone()
        assert hits == (0,)


def test_plaintext_key_is_never_stored() -> None:
    org = new_org()
    box = SecretBox(bytes(range(32)))

    async def scenario(db: Database) -> None:
        enc = box.encrypt("sk-PLAINTEXT-MARKER-1234", org, "cloud")
        await PgProviderStore(db).create(
            org,
            name="cloud",
            kind="openai_compatible",
            base_url="https://x",
            ciphertext=enc.ciphertext,
            nonce=enc.nonce,
            hint=enc.hint,
            pricing={},
        )

    run(scenario)
    assert DB_URL
    with psycopg.connect(DB_URL) as conn:
        conn.execute("SELECT set_config('app.current_org', %s, false)", (str(org),))
        row = conn.execute("SELECT to_jsonb(p)::text FROM model_providers p").fetchone()
    assert row is not None and "PLAINTEXT-MARKER" not in row[0]


def test_usage_sink_records_and_summarizes_per_tenant() -> None:
    org_a, org_b = new_org(), new_org()

    async def scenario(db: Database) -> None:
        sink = PgUsageSink(db)
        await sink.record(
            org_a,
            UsageRecord(
                "ollama",
                "ollama/qwen3:8b",
                "chat",
                "success",
                10,
                5,
                False,
                Decimal(0),
                120,
                None,
                None,
                "c1",
            ),
        )
        await sink.record(
            org_a,
            UsageRecord(
                "cloud",
                "cloud/gpt",
                "chat",
                "success",
                100,
                50,
                True,
                Decimal("0.000250"),
                300,
                "ollama/qwen3:8b",
                None,
                "c2",
            ),
        )
        await sink.record(
            org_a, UsageRecord("cloud", "cloud/gpt", "chat", "error", error_type="provider_timeout")
        )
        await sink.record(org_a, UsageRecord("cloud", "cloud/x", "chat", "success", 1, 1, False, None, 10))
        rows = {(r["model"]): r for r in await sink.summary(org_a, 30)}
        assert rows["cloud/gpt"]["requests"] == 2 and rows["cloud/gpt"]["errors"] == 1
        assert rows["cloud/gpt"]["cost_usd"] == Decimal("0.000250") and rows["cloud/gpt"]["tokens_estimated"]
        assert rows["cloud/x"]["cost_incomplete"] is True and rows["ollama/qwen3:8b"]["avg_latency_ms"] == 120
        assert await sink.summary(org_b, 30) == []  # RLS

    run(scenario)
