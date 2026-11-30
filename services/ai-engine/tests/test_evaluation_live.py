"""v0.17: an evaluation experiment with a REAL model (answers and judge), REAL embeddings and REAL PostgreSQL,
run by the evaluation worker. Retrieval metrics are deterministic given the index, but a small model's answers
and verdicts vary, so this asserts the experiment's guarantees (every pair is measured and stored, retrieval
metrics are computed, comparisons exist) and prints the measured values."""

import os
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ai_engine.config import Settings
from ai_engine.main import create_app
from tests.test_rag_live import DOC

OLLAMA = os.getenv("RAGZ_TEST_OLLAMA_URL")
DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
CHAT = os.getenv("RAGZ_TEST_CHAT_MODEL", "qwen3:0.6b")
EMBED = os.getenv("RAGZ_TEST_EMBED_MODEL", "all-minilm")

pytestmark = [
    pytest.mark.ollama,
    pytest.mark.skipif(
        not (OLLAMA and DB_URL), reason="needs RAGZ_TEST_OLLAMA_URL and RAGZ_TEST_DATABASE_URL"
    ),
]

CASES = [
    {
        "question": "What is the daily meal allowance?",
        "expected_answer": "The daily meal allowance is 60 dollars.",
        "expected_sources": ["travel"],
        "evidence": ["meal allowance is 60 dollars"],
        "should_refuse": False,
    },
    {
        "question": "How much can I spend on a hotel in New York?",
        "expected_answer": "Up to 250 dollars per night in New York.",
        "evidence": ["250 dollars per night in New York"],
        "should_refuse": False,
    },
    {
        "question": "When may flights be booked in premium economy?",
        "expected_answer": "Flights longer than six hours may be booked in premium economy.",
        "evidence": ["longer than six hours"],
        "should_refuse": False,
    },
    {"question": "How many weeks of parental leave do employees get?", "should_refuse": True},
]


def test_live_evaluation_experiment(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'live', %s)", (org, f"e-{org.hex[:20]}")
        )
    h = {"X-Organization-ID": str(org), "X-Actor": "api-key"}
    settings = Settings(
        environment="test",
        database_url=SecretStr(DB_URL),
        ollama_base_url=OLLAMA,
        storage_dir=str(tmp_path),
        ingestion_workers=0,
        workflow_workers=0,
        eval_workers=0,
        llm_first_token_timeout_seconds=180,
    )
    with TestClient(create_app(settings, checks=[])) as c:
        kb = c.post(
            "/v1/knowledge-bases",
            headers=h,
            json={
                "name": "Policies",
                "embedding_model": f"ollama/{EMBED}",
                "chunk_size": 300,
                "chunk_overlap": 30,
            },
        ).json()
        up = c.post(
            f"/v1/knowledge-bases/{kb['id']}/documents",
            params={"filename": "travel.md"},
            content=DOC.encode(),
            headers={**h, "Content-Type": "application/octet-stream"},
        )
        assert up.status_code == 202, up.text
        ingest = c.app.state.ingestion.worker  # type: ignore[attr-defined]
        while c.portal.call(ingest.run_once):  # type: ignore[union-attr]
            pass
        ds = c.post(
            "/v1/eval-datasets",
            headers=h,
            json={"name": "Travel", "knowledge_base_id": kb["id"], "cases": CASES},
        )
        assert ds.status_code == 201, ds.text
        exp = c.post(
            "/v1/eval-experiments",
            headers=h,
            json={
                "dataset_id": ds.json()["id"],
                "name": "Vector vs hybrid",
                "judge_model": f"ollama/{CHAT}",
                "configs": [
                    {"label": "Vector k=2", "model": f"ollama/{CHAT}", "strategy": "vector", "k": 2},
                    {"label": "Hybrid k=4", "model": f"ollama/{CHAT}", "strategy": "hybrid", "k": 4},
                ],
            },
        )
        assert exp.status_code == 202, exp.text
        worker = c.app.state.evaluation.worker  # type: ignore[attr-defined]
        t0 = time.perf_counter()
        assert c.portal.call(worker.run_once)  # type: ignore[union-attr]
        elapsed = time.perf_counter() - t0
        out = c.get(f"/v1/eval-experiments/{exp.json()['id']}", headers=h).json()

    assert out["status"] == "completed", out.get("error")
    s = out["summary"]
    assert s["done"] == 8 and len(out["results"]) == 8
    for cfg in s["configs"]:
        m = cfg["metrics"]
        assert cfg["counts"]["hit_rate"] == 3 and m["hit_rate"] is not None and m["ndcg_at_k"] is not None
        assert cfg["counts"]["refusal_correct"] == 4 and cfg["counts"]["latency_ms"] == 4
    assert any(c["metric"] == "ndcg_at_k" for c in s["comparisons"])
    verdicts = sum(1 for r in out["results"] if (r["output"].get("judge") or {}).get("reason") is not None)
    rows = [
        (
            cfg["label"],
            {k: round(v, 3) for k, v in cfg["metrics"].items() if v is not None and k != "cost_usd"},
        )
        for cfg in s["configs"]
    ]
    print(f"EVALUATION LIVE: {elapsed:.1f} s for 8 pairs, judge verdicts {verdicts}/8")
    for label, metrics in rows:
        print(f"  {label}: {metrics}")
    print(f"  suggestion: {s['suggestion']}")
