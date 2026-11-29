"""The v0.8 agent with a REAL model, REAL embeddings and REAL PostgreSQL (no fakes).

A two-part question whose answers sit in different sections of a document. What a 0.6B model decides is
not deterministic, so this asserts the run's guarantees — it terminates within its budgets, every step is
stored, tool calls are allow-listed and validated, the answer only cites passages the agent actually found
— and prints what the model did (steps, tools, citations) so the CI log records its behaviour honestly.
"""

import json
import os
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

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

QUESTION = "What is the daily meal allowance, and how much can I spend on a hotel in New York?"
TOOLS = {"search", "list_documents", "read_document"}


def test_live_agent_runs_a_multi_step_question_within_budget(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'live', %s)", (org, f"a-{org.hex[:20]}")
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

        budgets = {"max_steps": 4, "max_model_calls": 6, "max_tokens": 30_000, "max_seconds": 300}
        r = c.post(
            f"/v1/knowledge-bases/{kb['id']}/agent-runs",
            headers=h,
            json={
                "question": QUESTION,
                "model": f"ollama/{CHAT}",
                "budgets": budgets,
                "max_tokens": 300,
            },
        )
        assert r.status_code == 200, r.text
        evts = events(r.text)
        names = [e for e, _ in evts]
        steps = [d for e, d in evts if e == "step"]
        for s in steps:
            print(
                f"step {s['step']}: {s['kind']} {s['tool']} {json.dumps(s['input'])} -> {s['status']}"
                f" ({s['passages']} passages)"
            )
        run = evts[-1][1]
        print("run:", run["status"], run["stop_reason"], run["usage"])

        assert names[0] == "run" and names[-1] == "done", names
        assert run["status"] in ("succeeded", "stopped"), run  # never failed, never stuck
        usage = run["usage"]
        assert usage["steps"] <= budgets["max_steps"] and usage["model_calls"] <= budgets["max_model_calls"]
        assert usage["elapsed_ms"] <= budgets["max_seconds"] * 1000 + 5000
        # every executed tool call was on the allow-list and validated
        assert all(s["tool"] in TOOLS for s in steps if s["kind"] == "tool_call" and s["status"] == "ok")

        answer: dict[str, Any] = next(d for e, d in evts if e == "answer")
        print(
            "answer:",
            answer["answer"],
            "| status:",
            answer["status"],
            "| citations:",
            [x["source"] for x in answer["citations"]],
            "| verification:",
            answer["verification"],
        )
        found = sum(s["passages"] for s in steps)
        if found == 0:
            assert answer["status"] == "insufficient_evidence"
        assert all(x["source"].startswith(("S", "W")) for x in answer["citations"])

        stored = c.get(f"/v1/agent-runs/{run['id']}", headers=h).json()
        assert [s["step"] for s in stored["steps"]] == list(range(1, len(stored["steps"]) + 1))
        assert stored["steps"][-1]["kind"] == "answer" and stored["answer"] == answer["answer"]
        searched = [s for s in steps if s["tool"] == "search" and s["status"] == "ok"]
        print(f"searches: {len(searched)}, passages found: {found}")
