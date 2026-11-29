"""End-to-end RAG with a REAL model, REAL embeddings and REAL PostgreSQL (no fakes at all).

ingest a document -> worker indexes it with a real embedding model -> ask a question -> a real chat
model answers from the retrieved chunks -> follow-up question is condensed by the real model.
Runs in CI's `llm-e2e` job (tiny models on a CPU runner). What a 0.6B model writes is not
deterministic, so this asserts the pipeline's guarantees (the right chunk is retrieved and offered as
a source, an answer streams, everything is persisted), and records whether the model cited it.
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

DOC = """# Northwind travel policy

## Hotel limits

Employees may book hotels up to 180 dollars per night in Tampa and 250 dollars per night in New York.

## Meals

The daily meal allowance is 60 dollars. Alcohol is never reimbursed.

## Flights

Flights longer than six hours may be booked in premium economy.
"""


def events(text: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_live_rag_answers_from_the_right_chunk_and_handles_a_follow_up(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'live', %s)", (org, f"l-{org.hex[:20]}")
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
        )
        assert kb.status_code == 201, kb.text
        kb_id = kb.json()["id"]
        up = c.post(
            f"/v1/knowledge-bases/{kb_id}/documents",
            params={"filename": "travel.md"},
            content=DOC.encode(),
            headers={**h, "Content-Type": "application/octet-stream"},
        )
        assert up.status_code == 202, up.text
        worker = c.app.state.ingestion.worker  # type: ignore[attr-defined]
        while c.portal.call(worker.run_once):  # type: ignore[union-attr]
            pass
        doc = c.get(f"/v1/documents/{up.json()['document']['id']}", headers=h).json()
        assert doc["status"] == "indexed" and doc["chunk_count"] >= 3, doc

        r = c.post(
            f"/v1/knowledge-bases/{kb_id}/chat",
            headers=h,
            json={
                "message": "What is the daily meal allowance?",
                "model": f"ollama/{CHAT}",
                "max_tokens": 300,
            },
        )
        assert r.status_code == 200
        evts = events(r.text)
        names = [e for e, _ in evts]
        retrieval = dict(evts[0][1])
        print("sources:", [(s["source"], s["score"], s["excerpt"][:60]) for s in retrieval["sources"]])
        assert names[0] == "retrieval" and names[-1] == "done", names
        assert "60 dollars" in retrieval["sources"][0]["excerpt"]  # real embeddings found the right chunk
        answer = "".join(d["content"] for e, d in evts if e == "delta")
        done = evts[-1][1]
        print(
            "answer:",
            answer,
            "| status:",
            done["status"],
            "| citations:",
            [x["source"] for x in done["citations"]],
        )
        assert answer.strip() and done["model_called"] is True
        assert done["usage"]["completion_tokens"] > 0

        # follow-up: the real model rewrites it; retrieval should still land on a relevant chunk
        r2 = c.post(
            f"/v1/knowledge-bases/{kb_id}/chat",
            headers=h,
            json={
                "message": "And what about hotels in New York?",
                "model": f"ollama/{CHAT}",
                "max_tokens": 300,
                "conversation_id": retrieval["conversation_id"],
            },
        )
        evts2 = events(r2.text)
        retrieval2 = evts2[0][1]
        print("standalone:", retrieval2["standalone_query"])
        assert retrieval2["standalone_query"].strip()
        assert any("250 dollars" in s["excerpt"] for s in retrieval2["sources"]), retrieval2["sources"]
        assert evts2[-1][0] == "done"

        conv = c.get(f"/v1/conversations/{retrieval['conversation_id']}", headers=h).json()
        assert conv["message_count"] == 4
