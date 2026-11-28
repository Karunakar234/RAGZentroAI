"""End-to-end against a REAL Ollama server and a REAL model (no fakes at all).

Runs only when RAGZ_TEST_OLLAMA_URL is set (CI's `llm-e2e` job installs Ollama and pulls tiny
models). Locally:  RAGZ_TEST_OLLAMA_URL=http://localhost:11434 RAGZ_TEST_CHAT_MODEL=qwen3:0.6b \
                   RAGZ_TEST_EMBED_MODEL=all-minilm uv run pytest tests/test_llm_ollama_live.py
"""

import json
import os
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_engine.config import Settings
from ai_engine.main import create_app
from tests.fakes import FakeSink, FakeStore

OLLAMA = os.getenv("RAGZ_TEST_OLLAMA_URL")
CHAT = os.getenv("RAGZ_TEST_CHAT_MODEL", "qwen3:0.6b")
EMBED = os.getenv("RAGZ_TEST_EMBED_MODEL", "all-minilm")
H = {"X-Organization-ID": "00000000-0000-0000-0000-000000000001"}


@pytest.mark.ollama
def test_live_run_is_not_silently_skipped() -> None:
    """CI sets RAGZ_REQUIRE_OLLAMA=1 so a missing server fails the job instead of skipping every test."""
    if os.getenv("RAGZ_REQUIRE_OLLAMA") == "1":
        assert OLLAMA, "RAGZ_REQUIRE_OLLAMA=1 but RAGZ_TEST_OLLAMA_URL is not set"


live = pytest.mark.skipif(not OLLAMA, reason="RAGZ_TEST_OLLAMA_URL not set")
pytestmark = [pytest.mark.ollama]


@pytest.fixture(scope="module")
def client() -> Any:
    assert OLLAMA
    sink = FakeSink()
    app = create_app(
        Settings(environment="test", ollama_base_url=OLLAMA, llm_first_token_timeout_seconds=120),
        checks=[],
        provider_store=FakeStore(),
        usage_sink=sink,
    )
    with TestClient(app) as c:
        c.sink = sink  # type: ignore[attr-defined]
        yield c


def _find(models: list[dict[str, Any]], name: str) -> dict[str, Any]:
    """Ollama lists untagged pulls as "<name>:latest"."""
    wanted = {f"ollama/{name}", f"ollama/{name}:latest"}
    match = next((m for m in models if m["id"] in wanted), None)
    assert match, f"{name} not in {[m['id'] for m in models]}"
    return match


@live
def test_real_models_are_discovered_with_capabilities(client: TestClient) -> None:
    models = client.get("/v1/models", headers=H).json()["data"]
    assert _find(models, CHAT)["capabilities"]["chat"] is True
    assert _find(models, EMBED)["capabilities"]["embeddings"] is True


@live
def test_real_chat_completion(client: TestClient) -> None:
    r = client.post(
        "/v1/chat/completions",
        headers=H,
        json={
            "model": f"ollama/{CHAT}",
            "max_tokens": 64,
            "temperature": 0,
            "messages": [{"role": "user", "content": "Reply with exactly the word: pong"}],
        },
    )
    body = r.json()
    assert r.status_code == 200, body
    assert body["message"]["content"].strip(), "model produced no visible answer"
    assert body["usage"]["estimated"] is False and body["usage"]["completion_tokens"] > 0
    assert body["cost"]["usd"] == 0.0


@live
def test_real_streaming_chat(client: TestClient) -> None:
    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers=H,
        json={
            "model": f"ollama/{CHAT}",
            "stream": True,
            "max_tokens": 64,
            "temperature": 0,
            "messages": [{"role": "user", "content": "Count from 1 to 5."}],
        },
    ) as r:
        raw = r.read().decode()
    evs = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in raw.strip().split("\n\n")]
    kinds = [k for k, _ in evs]
    assert kinds[0] == "start" and kinds[-1] == "done", kinds
    assert kinds.count("delta") >= 2
    assert evs[-1][1]["usage"]["estimated"] is False


@live
def test_real_fallback_from_missing_model(client: TestClient) -> None:
    body = client.post(
        "/v1/chat/completions",
        headers=H,
        json={
            "model": "ollama/definitely-not-installed:1b",
            "fallback_models": [f"ollama/{CHAT}"],
            "max_tokens": 32,
            "messages": [{"role": "user", "content": "Say hi."}],
        },
    ).json()
    assert body["model"] == f"ollama/{CHAT}"
    assert body["attempts"] == [{"model": "ollama/definitely-not-installed:1b", "error": "model_not_found"}]


@live
def test_real_embeddings(client: TestClient) -> None:
    body = client.post(
        "/v1/embeddings",
        headers=H,
        json={"model": f"ollama/{EMBED}", "input": ["hello world", "vector search"]},
    ).json()
    assert len(body["data"]) == 2 and body["dimensions"] > 0
    assert all(len(d["embedding"]) == body["dimensions"] for d in body["data"])
