"""Integration: hybrid retrieval, filters, reranking and re-embedding against REAL PostgreSQL (as ragz_app).

The fake embedding is a bag-of-words hash: it matches identical words only. That makes the
difference between strategies observable: keyword search adds stemming ("refunded" ~ "refund"),
which the fake vector search cannot do.
"""

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from tests.test_rag_db import RagEnv, ScriptedModel, by_name, make_rag_env

DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]

BILLING = """# Billing

## Refunds

A refund is issued to the original card within five days.

## Invoices

Invoices are emailed monthly to the account owner.
"""
SECURITY = """# Security

## Passwords

Passwords are hashed with argon2 and never stored in plain text.
"""


class RerankServer:
    """Cross-encoder stand-in speaking the Jina/Cohere `/rerank` dialect."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "bge-reranker"}]})
        if request.url.path != "/v1/rerank":
            return httpx.Response(404)
        body = json.loads(request.content)
        self.calls.append(body)
        # prefers documents mentioning "argon2", then anything else in reverse input order
        scores = [(0.99 if "argon2" in d else 0.1 + i / 100) for i, d in enumerate(body["documents"])]
        return httpx.Response(
            200,
            json={
                "results": [{"index": i, "relevance_score": s} for i, s in enumerate(scores)],
                "usage": {"total_tokens": 42},
            },
        )


class Model(ScriptedModel):
    def __init__(self) -> None:
        super().__init__(
            models=["qwen3:8b", "all-minilm", "nomic-embed-text"],
            embed_dims={"all-minilm": 384, "nomic-embed-text": 768},
        )
        self.rerank_server = RerankServer()
        self.extra_hosts = {"rerank.local": self.rerank_server}


@pytest.fixture
def env(tmp_path: Path) -> Iterator[RagEnv]:
    yield from make_rag_env(tmp_path, Model())


def setup(env: RagEnv, **kb_settings: Any) -> dict[str, Any]:
    kb = env.kb(**kb_settings)
    for name, text in (("billing.md", BILLING), ("security.md", SECURITY)):
        assert env.upload(kb["id"], name, text).status_code == 202
    env.work()
    return kb


def search(env: RagEnv, kb_id: str, query: str, **extra: Any) -> dict[str, Any]:
    r = env.c.post(f"/v1/knowledge-bases/{kb_id}/search", headers=env.h, json={"query": query, **extra})
    assert r.status_code == 200, r.text
    return dict(r.json())


def contents(result: dict[str, Any]) -> list[str]:
    return [h["content"] for h in result["data"]]


# ------------------------------------------------------------------ strategies
def test_knowledge_base_defaults_and_strategy_differences(env: RagEnv) -> None:
    kb = setup(env)
    assert kb["retrieval_strategy"] == "hybrid" and kb["text_search_config"] == "english"
    query = "refunded cards"  # stems to refund + card; the hash embedding knows neither word form
    keyword = search(env, kb["id"], query, strategy="keyword")
    assert keyword["strategy"] == "keyword" and "refund is issued" in keyword["data"][0]["content"]
    assert keyword["data"][0]["keyword_coverage"] == 1.0 and keyword["data"][0]["vector_score"] is None
    vector = search(env, kb["id"], query, strategy="vector")
    refund_vec = next(h for h in vector["data"] if "refund is issued" in h["content"])
    assert (
        refund_vec["vector_score"] == 0 and "refund is issued" not in vector["data"][0]["content"]
    )  # vector misses it
    hybrid = search(env, kb["id"], query)  # KB default: hybrid
    assert hybrid["strategy"] == "hybrid" and "refund is issued" in hybrid["data"][0]["content"]
    top = hybrid["data"][0]
    assert (
        top["keyword_rank"] == 1
        and top["vector_rank"] is not None
        and top["score"] == pytest.approx(1 / 61 + 1 / (60 + top["vector_rank"]), abs=1e-4)
    )
    assert set(hybrid["timings_ms"]) == {"embed", "vector", "keyword"}


def test_headings_outrank_body_mentions(env: RagEnv) -> None:
    kb = env.kb()
    text = (
        "# Guide\n\n## Passwords\n\nRotate them yearly.\n\n## Other\n\nThe passwords page is linked below.\n"
    )
    env.upload(kb["id"], "guide.md", text)
    env.work()
    result = search(env, kb["id"], "passwords", strategy="keyword", k=2)
    assert contents(result)[0] == "Rotate them yearly."  # heading match (weight A) beats body match (B)


def test_weights_can_turn_a_hybrid_into_one_side(env: RagEnv) -> None:
    kb = setup(env)
    only_keyword = search(env, kb["id"], "refunded cards", vector_weight=0)
    assert "embed" not in only_keyword["timings_ms"] and all(
        h["vector_rank"] is None for h in only_keyword["data"]
    )


def test_unknown_words_and_stopwords_return_nothing_from_keyword_search(env: RagEnv) -> None:
    kb = setup(env)
    assert search(env, kb["id"], "the and of", strategy="keyword")["data"] == []
    assert search(env, kb["id"], "zebra", strategy="keyword")["data"] == []


# ------------------------------------------------------------------ filters (applied in SQL)
def test_metadata_filters(env: RagEnv) -> None:
    kb = setup(env)
    docs = {
        d["title"]: d
        for d in env.c.get(f"/v1/knowledge-bases/{kb['id']}/documents", headers=env.h).json()["data"]
    }
    sec_id = docs["security.md"]["id"]
    for strategy in ("vector", "keyword", "hybrid"):
        r = search(env, kb["id"], "refund passwords", strategy=strategy, filters={"document_ids": [sec_id]})
        assert r["data"] and all(h["document_id"] == sec_id for h in r["data"]), strategy
    r = search(env, kb["id"], "refund passwords invoices", filters={"heading": "invo"})
    assert contents(r) == ["Invoices are emailed monthly to the account owner."]
    r = search(env, kb["id"], "refund passwords", filters={"heading": "%"})  # LIKE wildcards are escaped
    assert r["data"] == []
    assert search(env, kb["id"], "refund", filters={"mime_types": ["application/pdf"]})["data"] == []
    assert search(env, kb["id"], "refund", filters={"created_after": "2999-01-01T00:00:00Z"})["data"] == []
    assert search(env, kb["id"], "refund", filters={"created_before": "2999-01-01T00:00:00Z"})["data"]
    bad = env.c.post(
        f"/v1/knowledge-bases/{kb['id']}/search",
        headers=env.h,
        json={"query": "x", "filters": {"mime_types": ["pdf"]}},
    )
    assert bad.status_code == 422


# ------------------------------------------------------------------ reranking
def test_llm_rerank_reorders_and_falls_back_on_bad_output(env: RagEnv) -> None:
    kb = setup(env, retrieval_strategy="hybrid_rerank", rerank_model="ollama/qwen3:8b")
    seen: list[str] = []

    def judge(body: dict[str, Any]) -> str:
        prompt = body["messages"][-1]["content"]
        seen.append(prompt)
        n = prompt.count("<passage n=")
        return json.dumps({"scores": list(range(n))})  # last passage best

    env.model.reply = judge
    r = search(env, kb["id"], "refund passwords invoices", k=3)
    assert r["strategy"] == "hybrid_rerank" and r["rerank_error"] is None and "rerank" in r["timings_ms"]
    scores = [h["rerank_score"] for h in r["data"]]
    assert scores == sorted(scores, reverse=True) and r["data"][0]["score"] == scores[0]
    assert "untrusted data" in env.model.chats[-1]["messages"][0]["content"]

    env.model.reply = lambda body: "I think they are all great!"
    r2 = search(env, kb["id"], "refund passwords invoices", k=3)
    assert r2["rerank_error"] and all(h.get("rerank_score") is None for h in r2["data"])  # fused order kept


def test_api_rerank_with_a_cross_encoder_provider(env: RagEnv) -> None:
    created = env.c.post(
        "/v1/providers",
        headers=env.h,
        json={"name": "xenc", "base_url": "http://rerank.local/v1", "api_key": "sk-rerank-123456789"},
    )
    assert created.status_code == 201, created.text
    kb = setup(env, retrieval_strategy="hybrid_rerank", rerank_model="xenc/bge-reranker", rerank_method="api")
    r = search(env, kb["id"], "refund passwords invoices", k=3)
    assert (
        r["rerank_error"] is None
        and "argon2" in r["data"][0]["content"]
        and r["data"][0]["rerank_score"] == 0.99
    )
    call = env.model.rerank_server.calls[-1]
    assert call["model"] == "bge-reranker" and call["query"] == "refund passwords invoices"
    assert DB_URL
    with psycopg.connect(DB_URL) as conn:
        conn.execute("SELECT set_config('app.current_org', %s, false)", (env.org,))
        row = conn.execute(
            "SELECT prompt_tokens, tokens_estimated FROM model_usage WHERE operation = 'rerank' "
            "ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    assert row == (42, False)


def test_api_rerank_on_a_provider_without_it_keeps_fused_order(env: RagEnv) -> None:
    kb = setup(env, retrieval_strategy="hybrid_rerank", rerank_model="ollama/qwen3:8b", rerank_method="api")
    r = search(env, kb["id"], "refund passwords", k=2)
    assert r["rerank_error"] == "rerank_unsupported" and r["data"]


# ------------------------------------------------------------------ settings and re-embedding
def test_settings_validation(env: RagEnv) -> None:
    r = env.c.post(
        "/v1/knowledge-bases",
        headers=env.h,
        json={"name": "x", "embedding_model": "ollama/all-minilm", "retrieval_strategy": "hybrid_rerank"},
    )
    assert r.status_code == 422
    kb = env.kb()
    bad = [
        {"text_search_config": "klingon"},
        {"vector_weight": 0, "keyword_weight": 0},
        {"vector_weight": 11},
        {"retrieval_strategy": "magic"},
        {"rerank_model": "no-provider"},
        {"name": None},
    ]
    for body in bad:
        assert env.c.patch(f"/v1/knowledge-bases/{kb['id']}", headers=env.h, json=body).status_code == 422, (
            body
        )
    r = env.c.patch(
        f"/v1/knowledge-bases/{kb['id']}", headers=env.h, json={"retrieval_strategy": "hybrid_rerank"}
    )
    assert r.status_code == 422  # no rerank model: rejected by the database constraint
    assert (
        env.c.post(
            f"/v1/knowledge-bases/{kb['id']}/search",
            headers=env.h,
            json={"query": "x", "strategy": "hybrid_rerank"},
        ).status_code
        == 400
    )
    ok = env.c.patch(
        f"/v1/knowledge-bases/{kb['id']}",
        headers=env.h,
        json={"vector_weight": 0.5, "keyword_weight": 2, "description": "d"},
    )
    assert ok.status_code == 200 and ok.json()["keyword_weight"] == 2 and ok.json()["documents_requeued"] == 0
    other = env.as_org(__import__("tests.test_ingestion_db", fromlist=["new_org"]).new_org())
    assert (
        env.c.patch(f"/v1/knowledge-bases/{kb['id']}", headers=other, json={"description": "x"}).status_code
        == 404
    )


def test_changing_the_embedding_model_re_embeds_every_document(env: RagEnv) -> None:
    kb = setup(env)
    r = env.c.patch(
        f"/v1/knowledge-bases/{kb['id']}", headers=env.h, json={"embedding_model": "ollama/nomic-embed-text"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["embedding_dimensions"] == 768 and r.json()["documents_requeued"] == 2
    assert env.work() == 2
    for d in env.c.get(f"/v1/knowledge-bases/{kb['id']}/documents", headers=env.h).json()["data"]:
        assert d["status"] == "indexed"
    assert DB_URL
    with psycopg.connect(DB_URL) as conn:
        conn.execute("SELECT set_config('app.current_org', %s, false)", (env.org,))
        dims = conn.execute(
            "SELECT DISTINCT embedding_dim FROM document_chunks WHERE knowledge_base_id = %s", (kb["id"],)
        ).fetchall()
    assert dims == [(768,)]
    assert "refund is issued" in search(env, kb["id"], "refund card", strategy="vector")["data"][0]["content"]


def test_changing_the_language_rebuilds_keyword_vectors(env: RagEnv) -> None:
    kb = setup(env)
    assert search(env, kb["id"], "refunded", strategy="keyword")["data"]  # english stemming
    r = env.c.patch(f"/v1/knowledge-bases/{kb['id']}", headers=env.h, json={"text_search_config": "simple"})
    assert r.json()["documents_requeued"] == 2
    env.work()
    assert search(env, kb["id"], "refunded", strategy="keyword")["data"] == []  # no stemming any more
    assert search(env, kb["id"], "refund", strategy="keyword")["data"]


# ------------------------------------------------------------------ chat uses the strategy
def test_chat_uses_strategy_and_filters(env: RagEnv) -> None:
    kb = setup(env)
    status, evts = env.ask(kb["id"], "refunded cards?", strategy="keyword")
    retrieval = by_name(evts, "retrieval")
    assert (
        status == 200
        and retrieval["strategy"] == "keyword"
        and "refund is issued" in retrieval["sources"][0]["excerpt"]
    )
    docs = {
        d["title"]: d["id"]
        for d in env.c.get(f"/v1/knowledge-bases/{kb['id']}/documents", headers=env.h).json()["data"]
    }
    _, evts2 = env.ask(kb["id"], "refunded cards?", filters={"document_ids": [docs["security.md"]]})
    assert all(s["document_id"] == docs["security.md"] for s in by_name(evts2, "retrieval")["sources"])
    assert env.ask(kb["id"], "x", strategy="hybrid_rerank")[0] == 400
