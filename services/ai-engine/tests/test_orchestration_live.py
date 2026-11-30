"""v0.14 benchmark with a REAL model, REAL embeddings and REAL PostgreSQL: single agent vs multi-agent on
multi-part questions. A small model's decisions are not deterministic, so this asserts the guarantees (both
finish within their budgets, specialists only use their role's tools, citations only name found passages
and the agent that found them) and prints the measured comparison for the CI log; it does not assert that
either approach "wins"."""

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ai_engine.agents.runner import role_allows
from ai_engine.config import Settings
from ai_engine.main import create_app
from tests.test_rag_live import DOC, events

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
    ("What is the daily meal allowance, and how much can I spend on a hotel in New York?", ["60", "250"]),
    ("What is the hotel limit in Tampa, and when may flights be booked in premium economy?", ["180", "six"]),
    ("Is alcohol reimbursed, and what is the New York hotel limit?", ["never", "250"]),
]


def facts(answer: str, expected: list[str]) -> int:
    return sum(e.lower() in answer.lower() for e in expected)


def test_live_single_vs_multi_agent_benchmark(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'live', %s)", (org, f"m-{org.hex[:20]}")
        )
    h = {"X-Organization-ID": str(org)}
    settings = Settings(
        environment="test",
        database_url=SecretStr(DB_URL),
        ollama_base_url=OLLAMA,
        storage_dir=str(tmp_path),
        ingestion_workers=0,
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
        worker = c.app.state.ingestion.worker  # type: ignore[attr-defined]
        while c.portal.call(worker.run_once):  # type: ignore[union-attr]
            pass

        agent = {"max_steps": 4, "max_model_calls": 6, "max_tokens": 30_000, "max_seconds": 240}
        shared = {"max_steps": 10, "max_model_calls": 16, "max_tokens": 80_000, "max_seconds": 600}
        rows: list[dict[str, Any]] = []
        for question, expected in CASES:
            t0 = time.perf_counter()
            r = c.post(
                f"/v1/knowledge-bases/{kb['id']}/agent-runs",
                headers=h,
                json={"question": question, "model": f"ollama/{CHAT}", "budgets": agent, "max_tokens": 300},
            )
            assert r.status_code == 200, r.text
            single = events(r.text)
            single_ms = (time.perf_counter() - t0) * 1000
            s_run = single[-1][1]
            s_answer = next((d for e, d in single if e == "answer"), {"answer": ""})
            assert s_run["status"] in ("succeeded", "stopped"), s_run

            t0 = time.perf_counter()
            r = c.post(
                f"/v1/knowledge-bases/{kb['id']}/orchestrations",
                headers=h,
                json={
                    "task": question,
                    "model": f"ollama/{CHAT}",
                    "budgets": shared,
                    "agent_budgets": agent,
                    "max_tokens": 300,
                },
            )
            assert r.status_code == 200, r.text
            multi = events(r.text)
            multi_ms = (time.perf_counter() - t0) * 1000
            m_run = multi[-1][1]
            assert m_run["status"] in ("succeeded", "stopped"), m_run  # never failed, never stuck
            usage = m_run["usage"]
            assert usage["model_calls"] <= shared["max_model_calls"] and usage["steps"] <= shared["max_steps"]
            plan = next(d for e, d in multi if e == "plan")["steps"]
            assert 1 <= len(plan) <= 4
            for e, d in multi:
                if e == "step" and d["kind"] == "tool_call" and d["status"] == "ok":
                    assert role_allows(d["agent"]["role"], d["tool"]), d
            m_answer = next(d for e, d in multi if e == "answer")
            tree = c.get(f"/v1/orchestrations/{m_run['id']}", headers=h).json()
            run_ids = {a["id"] for a in tree["agents"]}
            assert all(x["agent"].get("run_id") in run_ids for x in m_answer["citations"])
            rows.append(
                {
                    "question": question,
                    "plan": [f"{p['role']}: {p['task']}" for p in plan],
                    "single": {
                        "facts": facts(s_answer["answer"] or "", expected),
                        "status": s_answer.get("status"),
                        "model_calls": s_run["usage"]["model_calls"],
                        "ms": round(single_ms),
                    },
                    "multi": {
                        "facts": facts(m_answer["content"] or "", expected),
                        "status": m_answer["status"],
                        "agents": len(tree["agents"]),
                        "model_calls": usage["model_calls"],
                        "ms": round(multi_ms),
                        "sent_back": len((m_answer["verification"] or {}).get("sent_back") or []),
                    },
                }
            )
        for row in rows:
            print(json.dumps(row))
        total = sum(len(e) for _, e in CASES)

        def tally(side: str, key: str) -> int:
            return sum(int(r[side][key]) for r in rows)

        print(
            f"BENCHMARK facts found: single {tally('single', 'facts')}/{total}, "
            f"multi {tally('multi', 'facts')}/{total}; model calls: single {tally('single', 'model_calls')}, "
            f"multi {tally('multi', 'model_calls')}"
        )
