"""v0.16: workflow templates with a REAL model, REAL embeddings and REAL PostgreSQL, executed by the workflow
worker. A small model's answers vary, so this asserts the run's guarantees (it finishes, every node has a
stored step, branches are followed, budgets hold) and prints what happened."""

import json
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


def test_live_workflow_templates(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'live', %s)", (org, f"w-{org.hex[:20]}")
        )
    h = {"X-Organization-ID": str(org), "X-Actor": "api-key"}
    settings = Settings(
        environment="test",
        database_url=SecretStr(DB_URL),
        ollama_base_url=OLLAMA,
        storage_dir=str(tmp_path),
        ingestion_workers=0,
        workflow_workers=0,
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
        worker = c.app.state.workflows.worker  # type: ignore[attr-defined]
        results = []
        for key, inp in [
            ("document-qa", {"question": "What is the daily meal allowance?"}),
            ("triage-approval", {"message": "Is alcohol reimbursed?", "customer": "Sam"}),
        ]:
            wf = c.post(
                "/v1/workflows",
                headers=h,
                json={
                    "name": key,
                    "template": {"key": key, "knowledge_base_id": kb["id"], "model": f"ollama/{CHAT}"},
                },
            ).json()
            assert wf["problems"] == [], wf["problems"]
            assert c.post(f"/v1/workflows/{wf['id']}/publish", headers=h, json={}).status_code == 200
            t0 = time.perf_counter()
            run = c.post(f"/v1/workflows/{wf['id']}/runs", headers=h, json={"input": inp}).json()
            while c.portal.call(worker.run_once):  # type: ignore[union-attr]
                pass
            done = c.get(f"/v1/workflow-runs/{run['id']}", headers=h).json()
            ms = round((time.perf_counter() - t0) * 1000)
            steps = {s["node_id"]: s["status"] for s in done["steps"]}
            print(
                json.dumps(
                    {
                        "template": key,
                        "status": done["status"],
                        "steps": steps,
                        "usage": done["usage"],
                        "ms": ms,
                        "output": done["output"],
                    },
                    default=str,
                )[:1500]
            )
            assert done["status"] == "succeeded", done.get("error")
            graph_nodes = {n["id"] for n in done["graph"]["nodes"]}
            assert set(steps) == graph_nodes  # every node has a stored step (ran or skipped)
            assert done["usage"]["model_calls"] <= 40
            results.append((key, ms))
        print("WORKFLOW LIVE:", results)
