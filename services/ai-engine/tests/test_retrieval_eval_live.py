"""Retrieval quality on the labelled set in benchmarks/retrieval, with a REAL embedding model.

Runs in CI's llm-e2e job (real Ollama `all-minilm` embeddings, real PostgreSQL). It prints Recall@k
and MRR for each strategy (visible with `-rP`). Assertions are deliberately loose floors that catch a
broken pipeline; the printed numbers are the measurement, recorded in TEST_RESULTS.md.
"""

import json
import os
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ai_engine.config import Settings
from ai_engine.main import create_app
from ai_engine.retrieval.evaluation import first_relevant_rank, metrics

OLLAMA = os.getenv("RAGZ_TEST_OLLAMA_URL")
DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
EMBED = os.getenv("RAGZ_TEST_EMBED_MODEL", "all-minilm")
CHAT = os.getenv("RAGZ_TEST_CHAT_MODEL", "qwen3:0.6b")
BENCH = Path(__file__).resolve().parents[3] / "benchmarks" / "retrieval"

pytestmark = [
    pytest.mark.ollama,
    pytest.mark.skipif(
        not (OLLAMA and DB_URL), reason="needs RAGZ_TEST_OLLAMA_URL and RAGZ_TEST_DATABASE_URL"
    ),
]


def test_retrieval_quality_by_strategy(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    questions = json.loads((BENCH / "questions.json").read_text())["questions"]
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'eval', %s)", (org, f"e-{org.hex[:20]}")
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
                "name": "eval",
                "embedding_model": f"ollama/{EMBED}",
                "chunk_size": 400,
                "chunk_overlap": 40,
                "rerank_model": f"ollama/{CHAT}",
            },
        ).json()
        for f in sorted((BENCH / "corpus").glob("*.md")):
            r = c.post(
                f"/v1/knowledge-bases/{kb['id']}/documents",
                params={"filename": f.name},
                content=f.read_bytes(),
                headers={**h, "Content-Type": "application/octet-stream"},
            )
            assert r.status_code == 202, r.text
        worker = c.app.state.ingestion.worker  # type: ignore[attr-defined]
        while c.portal.call(worker.run_once):  # type: ignore[union-attr]
            pass
        docs = c.get(f"/v1/knowledge-bases/{kb['id']}/documents", headers=h).json()["data"]
        assert all(d["status"] == "indexed" for d in docs), docs
        print(
            f"\ncorpus: {len(docs)} documents, {sum(d['chunk_count'] for d in docs)} chunks; "
            f"{len(questions)} questions; embeddings {EMBED}; rerank judge {CHAT}"
        )

        results = {}
        for strategy in ("vector", "keyword", "hybrid", "hybrid_rerank"):
            ranks: list[int | None] = []
            by_type: dict[str, list[int | None]] = {"lexical": [], "paraphrase": []}
            rerank_errors = 0
            for item in questions:
                r = c.post(
                    f"/v1/knowledge-bases/{kb['id']}/search",
                    headers=h,
                    json={"query": item["q"], "k": 5, "strategy": strategy},
                )
                assert r.status_code == 200, r.text
                body = r.json()
                rerank_errors += bool(body.get("rerank_error"))
                hits = [f"{x['title']}\n{x['content']}" for x in body["data"]]
                rank = first_relevant_rank(
                    hits, lambda t, it=item: t.startswith(it["doc"]) and it["contains"] in t
                )
                ranks.append(rank)
                by_type[item["type"]].append(rank)
            results[strategy] = metrics(ranks)
            print(
                f"{strategy:14s} {results[strategy].row()}"
                f" | lexical MRR {metrics(by_type['lexical']).mrr:.3f}"
                f" | paraphrase MRR {metrics(by_type['paraphrase']).mrr:.3f}"
                + (f" | rerank errors {rerank_errors}" if strategy == "hybrid_rerank" else "")
            )

        # ---- v0.6 routing: same hybrid retrieval, different query plans ----------------------------
        multi = json.loads((BENCH / "questions.json").read_text())["multi"]
        cut = 7  # compare every plan on the same number of passages
        routing_results: dict[str, float] = {}
        for routing in ("off", "auto", "expand"):
            ranks = []
            for item in questions:
                body = c.post(
                    f"/v1/knowledge-bases/{kb['id']}/search",
                    headers=h,
                    json={
                        "query": item["q"],
                        "k": 5,
                        "strategy": "hybrid",
                        "routing": routing,
                        "planner_model": f"ollama/{CHAT}",
                    },
                ).json()
                hits = [f"{x['title']}\n{x['content']}" for x in body["data"]]
                ranks.append(
                    first_relevant_rank(
                        hits, lambda t, it=item: t.startswith(it["doc"]) and it["contains"] in t
                    )
                )
            coverage, sources = [], []
            for item in multi:
                body = c.post(
                    f"/v1/knowledge-bases/{kb['id']}/search",
                    headers=h,
                    json={
                        "query": item["q"],
                        "k": 5,
                        "strategy": "hybrid",
                        "routing": routing,
                        "planner_model": f"ollama/{CHAT}",
                    },
                ).json()
                hits = [f"{x['title']}\n{x['content']}" for x in body["data"][:cut]]
                found = sum(
                    any(t.startswith(doc) and phrase in t for t in hits) for doc, phrase in item["needs"]
                )
                coverage.append(found / len(item["needs"]))
                sources.append((body.get("plan") or {}).get("source", "off"))
            routing_results[routing] = sum(coverage) / len(coverage)
            print(
                f"routing {routing:6s} single-question {metrics(ranks).row()}"
                f" | multi-evidence coverage@{cut} {routing_results[routing]:.3f}"
                f" (all parts found: {sum(x == 1 for x in coverage)}/{len(multi)})"
                f" | plan sources {sorted(set(sources))}"
            )

    # floors that only a broken pipeline would miss
    assert results["vector"].recall_at_5 >= 0.5
    assert results["hybrid"].recall_at_5 >= 0.5
    assert routing_results["off"] >= 0.5
