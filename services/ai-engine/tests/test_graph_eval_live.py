"""Multi-hop retrieval with REAL embeddings, compared three ways (CI's llm-e2e job):

- hybrid:          v0.5 vector + keyword retrieval, no graph;
- graph (model):   facts extracted while indexing by the real small chat model;
- graph (gold):    the facts written in the corpus, inserted directly, as an upper bound for extraction.

The metric is whether the second-hop document (the team document, which never names the project) is in
the top 5. Assertions are loose floors that catch a broken pipeline; the printed numbers are the
measurement recorded in TEST_RESULTS.md / IMPLEMENTATION_STATUS.md.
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
from ai_engine.graph.extract import ChunkFacts, parse_extraction
from ai_engine.graph.store import save_facts
from ai_engine.main import create_app
from tests.test_graph_db import fake_extraction

OLLAMA = os.getenv("RAGZ_TEST_OLLAMA_URL")
DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
EMBED = os.getenv("RAGZ_TEST_EMBED_MODEL", "all-minilm")
CHAT = os.getenv("RAGZ_TEST_CHAT_MODEL", "qwen3:0.6b")
BENCH = Path(__file__).resolve().parents[3] / "benchmarks" / "graph"

pytestmark = [
    pytest.mark.ollama,
    pytest.mark.skipif(
        not (OLLAMA and DB_URL), reason="needs RAGZ_TEST_OLLAMA_URL and RAGZ_TEST_DATABASE_URL"
    ),
]


def test_live_multi_hop_retrieval_hybrid_vs_graph(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'live', %s)", (org, f"g-{org.hex[:20]}")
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
    docs = [(p.name, p.read_text()) for p in sorted((BENCH / "corpus").glob("*.md"))]
    questions = json.loads((BENCH / "questions.json").read_text())["questions"]

    with TestClient(create_app(settings, checks=[])) as c:
        worker = c.app.state.ingestion.worker  # type: ignore[attr-defined]

        def make_kb(name: str, **extra: Any) -> str:
            r = c.post(
                "/v1/knowledge-bases",
                headers=h,
                json={"name": name, "embedding_model": f"ollama/{EMBED}", "chunk_size": 1000, **extra},
            )
            assert r.status_code == 201, r.text
            for filename, text in docs:
                up = c.post(
                    f"/v1/knowledge-bases/{r.json()['id']}/documents",
                    params={"filename": filename},
                    content=text.encode(),
                    headers={**h, "Content-Type": "application/octet-stream"},
                )
                assert up.status_code == 202, up.text
            while c.portal.call(worker.run_once):  # type: ignore[union-attr]
                pass
            return str(r.json()["id"])

        plain = make_kb("plain")
        extracted = make_kb("extracted", graph_model=f"ollama/{CHAT}")
        gold = make_kb("gold")

        # gold facts: parse the corpus sentences and store them exactly as extraction would
        async def insert_gold() -> None:
            db = c.app.state.graph.store.db  # type: ignore[attr-defined]
            async with db.tenant(org) as conn:
                cur = await conn.execute(
                    """SELECT c.id, c.content, c.document_id FROM document_chunks c
                       WHERE c.knowledge_base_id = %s""",
                    (uuid.UUID(gold),),
                )
                for row in await cur.fetchall():
                    facts = parse_extraction(json.dumps(fake_extraction(row["content"])), row["content"])
                    assert isinstance(facts, ChunkFacts)
                    await save_facts(conn, org, uuid.UUID(gold), row["document_id"], [(row["id"], facts)])

        c.portal.call(insert_gold)

        stats = {
            name: c.get(f"/v1/knowledge-bases/{kb}/graph", headers=h).json()
            for name, kb in (("extracted", extracted), ("gold", gold))
        }
        print(
            "\ngraph sizes:", {k: (v["entities"], v["relations"], v["documents"]) for k, v in stats.items()}
        )

        # what the real model extracted (diagnostics in the CI log)
        listed = c.get(
            f"/v1/knowledge-bases/{extracted}/graph/entities", headers=h, params={"limit": 200}
        ).json()
        facts: set[str] = set()
        for e in listed["data"]:
            detail = c.get(f"/v1/knowledge-bases/{extracted}/graph/entities/{e['id']}", headers=h).json()
            facts |= {f"{r['source_name']} -{r['type']}-> {r['target_name']}" for r in detail["relations"]}
        print("model-extracted entities:", sorted(f"{e['name']} ({e['type']})" for e in listed["data"]))
        print("model-extracted relations:", sorted(facts))

        runs = {
            "hybrid": (plain, "hybrid"),
            "graph (model)": (extracted, "graph"),
            "graph (gold)": (gold, "graph"),
        }
        found = dict.fromkeys(runs, 0)
        for q in questions:
            line = []
            for name, (kb, strategy) in runs.items():
                r = c.post(
                    f"/v1/knowledge-bases/{kb}/search",
                    headers=h,
                    json={"query": q["question"], "k": 5, "strategy": strategy},
                )
                assert r.status_code == 200, r.text
                titles = [x["title"] for x in r.json()["data"]]
                hit = q["hop_target"] in titles
                found[name] += hit
                line.append(f"{name}={'Y' if hit else '-'}")
            print(f"{q['question'][:60]:60} {' '.join(line)}")
        n = len(questions)
        print("hop-2 document in top 5:", {k: f"{v}/{n}" for k, v in found.items()})
        assert stats["gold"]["relations"] >= 20  # the gold graph was stored
        assert found["graph (gold)"] >= found["hybrid"]  # the mechanism never loses to its own fallback
