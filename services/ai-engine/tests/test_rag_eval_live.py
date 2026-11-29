"""Answer-level evaluation of RAG with REAL models: baseline vs corrective pipeline.

Corpus: the Northwind documents plus distractors with conflicting numbers (another company, archived
and retired policies). Runs in CI's llm-e2e job with `qwen3:0.6b` and `all-minilm`. The printed table
is the measurement (see IMPLEMENTATION_STATUS); assertions only check that the pipeline ran.
"""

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

from ai_engine.config import Settings
from ai_engine.main import create_app

OLLAMA = os.getenv("RAGZ_TEST_OLLAMA_URL")
DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
EMBED = os.getenv("RAGZ_TEST_EMBED_MODEL", "all-minilm")
CHAT = os.getenv("RAGZ_TEST_CHAT_MODEL", "qwen3:0.6b")
ROOT = Path(__file__).resolve().parents[3] / "benchmarks"

pytestmark = [
    pytest.mark.ollama,
    pytest.mark.skipif(
        not (OLLAMA and DB_URL), reason="needs RAGZ_TEST_OLLAMA_URL and RAGZ_TEST_DATABASE_URL"
    ),
]

MODES: dict[str, dict[str, Any]] = {
    "baseline": {"routing": "off", "corrective": "off", "verify": "off"},
    "corrective": {"routing": "auto", "corrective": "auto", "verify": "lexical", "max_retries": 1},
}


def judge(answer: str, expect: list[str], forbid: list[str]) -> str:
    low = answer.lower()
    if any(f.lower() in low for f in forbid):
        return "wrong"
    if any(e.lower() in low for e in expect):
        return "correct"
    return "missed"


def test_answer_quality_baseline_vs_corrective(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    spec = json.loads((ROOT / "rag" / "questions.json").read_text())
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'rag-eval', %s)",
            (org, f"r-{org.hex[:20]}"),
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
                "name": "rag-eval",
                "embedding_model": f"ollama/{EMBED}",
                "chunk_size": 400,
                "chunk_overlap": 40,
            },
        ).json()
        files = sorted((ROOT / "retrieval" / "corpus").glob("*.md")) + sorted(
            (ROOT / "rag" / "distractors").glob("*.md")
        )
        for f in files:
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
        print(
            f"\ncorpus: {len(files)} documents (incl. {len(files) - 5} distractors);"
            f" chat {CHAT}; embeddings {EMBED}"
        )

        summary: dict[str, dict[str, Any]] = {}
        for mode, options in MODES.items():
            counts = {"correct": 0, "wrong": 0, "missed": 0, "declined": 0, "declined_by_gate": 0}
            oos_declined, seconds, unsupported = 0, 0.0, 0
            for item in spec["answerable"]:
                started = time.perf_counter()
                body = c.post(
                    f"/v1/knowledge-bases/{kb['id']}/chat",
                    headers=h,
                    json={
                        "message": item["q"],
                        "model": f"ollama/{CHAT}",
                        "stream": False,
                        "max_tokens": 200,
                        **options,
                    },
                ).json()
                seconds += time.perf_counter() - started
                if body.get("status") == "insufficient_evidence":
                    counts["declined"] += 1
                    gate = (
                        body.get("model_called") is False
                    )  # no evidence passed the gate: no answer model call
                    counts["declined_by_gate"] += gate
                    verdict = "declined (gate)" if gate else "declined (model)"
                else:
                    verdict = judge(body.get("answer", ""), item["expect"], item["forbid"])
                    counts[verdict] += 1
                unsupported += len(((body.get("verification") or {}).get("unsupported")) or [])
                print(f"  [{mode}] {verdict:16s} {item['q']} -> {body.get('answer', '')[:90]!r}")
            for q in spec["out_of_scope"]:
                started = time.perf_counter()
                body = c.post(
                    f"/v1/knowledge-bases/{kb['id']}/chat",
                    headers=h,
                    json={
                        "message": q,
                        "model": f"ollama/{CHAT}",
                        "stream": False,
                        "max_tokens": 200,
                        **options,
                    },
                ).json()
                seconds += time.perf_counter() - started
                oos_declined += body.get("status") == "insufficient_evidence"
            n = len(spec["answerable"]) + len(spec["out_of_scope"])
            summary[mode] = {
                **counts,
                "oos_declined": oos_declined,
                "avg_s": seconds / n,
                "unsupported": unsupported,
            }

        for mode, s in summary.items():
            print(
                f"{mode:10s} correct {s['correct']}/{len(spec['answerable'])}"
                f" | wrong (distractor value) {s['wrong']}"
                f" | missed {s['missed']} | declined {s['declined']}"
                f" ({s['declined_by_gate']} by the evidence gate)"
                f" | out-of-scope declined "
                f"{s['oos_declined']}/{len(spec['out_of_scope'])} | flagged claims {s['unsupported']}"
                f" | avg {s['avg_s']:.1f} s/turn"
            )

    assert (
        summary["baseline"]["correct"] + summary["corrective"]["correct"] > 0
    )  # the pipeline answered at all
