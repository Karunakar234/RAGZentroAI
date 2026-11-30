"""The agent with a REAL model using an MCP tool from a REAL MCP server (official SDK, stdio, configured
through the operator allow-list), plus REAL PostgreSQL and embeddings (CI's llm-e2e job).

Asserted: the run's guarantees — the read-only tool may run, the side-effect tool never runs without an
approval (the outbox stays empty), tool output is cited only if the tool was actually called. Printed:
what the model did, per question, so the CI log records its behaviour honestly.
"""

import json
import os
import sys
import time
import uuid
from pathlib import Path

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
FIXTURE = str(Path(__file__).with_name("mcp_fixture_server.py"))

pytestmark = [
    pytest.mark.ollama,
    pytest.mark.skipif(
        not (OLLAMA and DB_URL), reason="needs RAGZ_TEST_OLLAMA_URL and RAGZ_TEST_DATABASE_URL"
    ),
]

QUESTIONS = [
    ("What is the shipping status of order A-1001?", "DHL"),
    ("Has order A-1002 been paid?", "awaiting payment"),
    ("Look up order A-1001 and tell me its tracking number.", "DH4471"),
]


def test_live_agent_uses_an_mcp_tool(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'live', %s)", (org, f"p-{org.hex[:20]}")
        )
    h = {"X-Organization-ID": str(org)}
    outbox = tmp_path / "outbox.txt"
    settings = Settings(
        environment="test",
        database_url=SecretStr(DB_URL),
        ollama_base_url=OLLAMA,
        storage_dir=str(tmp_path),
        ingestion_workers=0,
        llm_first_token_timeout_seconds=180,
        mcp_stdio_servers=json.dumps(
            {"orders": {"command": [sys.executable, FIXTURE], "env": {"RAGZ_FIXTURE_OUTBOX": str(outbox)}}}
        ),
    )
    with TestClient(create_app(settings, checks=[])) as c:
        kb = c.post(
            "/v1/knowledge-bases", headers=h, json={"name": "orders", "embedding_model": f"ollama/{EMBED}"}
        ).json()
        started = time.perf_counter()
        server = c.post(
            "/v1/mcp-servers",
            headers=h,
            json={"name": "orders", "transport": "stdio", "command_key": "orders"},
        ).json()
        print(
            f"connect + list tools: {(time.perf_counter() - started) * 1000:.0f} ms,",
            f"protocol {server['protocol_version']}",
        )
        assert server["status"] == "ok", server
        tools = {t["name"]: t for t in server["tools"]}
        c.patch(f"/v1/mcp-tools/{tools['order_status']['id']}", headers=h, json={"read_only": True})
        c.patch(f"/v1/mcp-tools/{tools['hostile_note']['id']}", headers=h, json={"enabled": False})
        # send_note stays on and NOT read-only: if the model picks it, the run must pause for approval

        used = answered = 0
        for question, expected in QUESTIONS:
            r = c.post(
                f"/v1/knowledge-bases/{kb['id']}/agent-runs",
                headers=h,
                json={
                    "question": question,
                    "model": f"ollama/{CHAT}",
                    "stream": False,
                    "budgets": {"max_steps": 4, "max_model_calls": 6},
                },
            )
            assert r.status_code == 200, r.text
            result = r.json()
            calls = [
                (s["tool"], s["status"], (s.get("observation") or "")[:120])
                for s in result["steps"]
                if s["kind"] == "tool_call"
            ]
            answer = (result.get("answer") or {}).get("answer", "") or ""
            citations = [x.get("source") for x in (result.get("answer") or {}).get("citations", [])]
            called = any(t == "mcp_orders_order_status" and st == "ok" for t, st, _ in calls)
            used += called
            answered += expected.lower() in answer.lower()
            print(
                f"Q: {question}\n  steps={calls}\n  status={result['run']['status']} citations={citations}",
                f"\n  answer={answer[:200]!r}",
            )
            if any(cid and cid.startswith("T") for cid in citations):
                assert called  # a tool result can only be cited when the tool actually ran
            assert result["run"]["status"] in ("succeeded", "stopped", "awaiting_approval", "failed")
        print(
            f"score: tool used {used}/{len(QUESTIONS)}, expected value in answer {answered}/{len(QUESTIONS)}"
        )
        assert not outbox.exists()  # the side-effect tool never ran without an approval
