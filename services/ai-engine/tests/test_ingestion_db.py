"""Integration: the full ingestion pipeline against REAL PostgreSQL (V1..V4, connected as ragz_app).

The embedding model is a fake Ollama behind httpx.MockTransport returning deterministic 384-dim
bag-of-words vectors, so retrieval quality is predictable. Everything else is real: API, detection,
extraction, chunking, storage, worker, SECURITY DEFINER claim function, RLS and pgvector search.
The worker is driven step by step (`ingestion_workers=0` + `run_once`) to make tests deterministic.
"""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ai_engine.config import Settings
from ai_engine.main import create_app
from tests.docgen import make_docx, make_pdf
from tests.fakes import ollama_server, router

DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]
EMBED = "ollama/all-minilm"


async def fake_resolver(host: str, port: int) -> list[str]:
    return ["10.0.0.2"]


def new_org() -> str:
    assert DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'test', %s)", (org, f"t-{org.hex[:20]}")
        )
    return str(org)


class Env:
    def __init__(self, client: TestClient, storage: Path, ollama: Any) -> None:
        self.c = client
        self.ollama = ollama
        self.storage = storage
        self.org = new_org()
        self.h = {"X-Organization-ID": self.org}

    def as_org(self, org: str) -> dict[str, str]:
        return {"X-Organization-ID": org}

    def kb(self, name: str = "Docs", **extra: Any) -> dict[str, Any]:
        r = self.c.post(
            "/v1/knowledge-bases", headers=self.h, json={"name": name, "embedding_model": EMBED, **extra}
        )
        assert r.status_code == 201, r.text
        return dict(r.json())

    def upload(
        self, kb_id: str, filename: str, data: bytes | str, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        body = data.encode() if isinstance(data, str) else data
        return self.c.post(
            f"/v1/knowledge-bases/{kb_id}/documents",
            params={"filename": filename},
            content=body,
            headers={**(headers or self.h), "Content-Type": "application/octet-stream"},
        )

    def work(self, max_jobs: int = 20) -> int:
        """Run the worker until the queue is empty; returns jobs processed."""
        worker = self.c.app.state.ingestion.worker  # type: ignore[attr-defined]
        n = 0
        while n < max_jobs and self.c.portal.call(worker.run_once):  # type: ignore[union-attr]
            n += 1
        return n

    def doc(self, doc_id: str) -> dict[str, Any]:
        r = self.c.get(f"/v1/documents/{doc_id}", headers=self.h)
        assert r.status_code == 200, r.text
        return dict(r.json())


def make_env(tmp_path: Path, workers: int = 0, **ollama: Any) -> Iterator[Env]:
    assert DB_URL
    settings = Settings(
        environment="test",
        database_url=SecretStr(DB_URL),
        ollama_base_url="http://ollama.local",
        secrets_key=SecretStr("AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="),
        allow_private_provider_urls=True,
        storage_dir=str(tmp_path / "storage"),
        ingestion_workers=workers,
        ingestion_poll_seconds=0.05,
        ingestion_backoff_seconds=0,
        max_upload_mb=1,
        embed_batch_size=4,
    )
    fake = ollama_server(models=["all-minilm"], **ollama)
    client = httpx.AsyncClient(transport=router({"ollama.local": fake}))
    app = create_app(settings, checks=[], http_client=client, resolver=fake_resolver)
    with TestClient(app) as c:
        e = Env(c, tmp_path / "storage", fake)
        if workers:
            yield e
            return
        # The queue is global (claiming is cross-tenant). Drain jobs left by earlier runs so that
        # per-test job counts are exact; their files are gone, so they fail as file_missing.
        e.work(10_000)
        yield e


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    yield from make_env(tmp_path, embed_dim=384)


GUIDE = """# Billing guide

Invoices are generated on the first day of every month and emailed to the account owner.

## Refunds

Refund requests must be submitted within thirty days of the invoice date.
Approved refunds return to the original card.

## Security

Passwords are hashed with argon2. Two factor authentication is required for administrators.
"""


# ------------------------------------------------------------------ knowledge bases
def test_create_kb_probes_dimensions_and_validates(env: Env) -> None:
    kb = env.kb()
    assert kb["embedding_dimensions"] == 384 and kb["chunk_size"] == 1000 and kb["document_count"] == 0
    r = env.c.post("/v1/knowledge-bases", headers=env.h, json={"name": "Docs", "embedding_model": EMBED})
    assert r.status_code == 409
    r = env.c.post(
        "/v1/knowledge-bases",
        headers=env.h,
        json={"name": "x", "embedding_model": EMBED, "chunk_overlap": 600},
    )
    assert r.status_code == 422
    r = env.c.post(
        "/v1/knowledge-bases", headers=env.h, json={"name": "x", "embedding_model": "ollama/missing"}
    )
    assert r.status_code in (404, 502) and "secret upstream" not in r.text
    assert [k["name"] for k in env.c.get("/v1/knowledge-bases", headers=env.h).json()["data"]] == ["Docs"]


def test_unsupported_embedding_dimension_is_rejected(tmp_path: Path) -> None:
    for e in make_env(tmp_path, embed_dim=100):
        r = e.c.post("/v1/knowledge-bases", headers=e.h, json={"name": "x", "embedding_model": EMBED})
        assert r.status_code == 400 and r.json()["code"] == "unsupported_dimensions"


# ------------------------------------------------------------------ pipeline
def test_upload_index_search_end_to_end(env: Env) -> None:
    kb = env.kb(chunk_size=200, chunk_overlap=20)
    r = env.upload(kb["id"], "guide.md", GUIDE)
    assert r.status_code == 202, r.text
    doc = r.json()["document"]
    assert r.json()["outcome"] == "created" and doc["status"] == "pending" and doc["job_status"] == "queued"

    assert env.work() == 1
    doc = env.doc(doc["id"])
    assert doc["status"] == "indexed" and doc["chunk_count"] >= 3 and doc["job_progress"] == 100
    assert doc["jobs"][0]["status"] == "succeeded" and doc["versions"][0]["version"] == 1

    chunks = env.c.get(f"/v1/documents/{doc['id']}/chunks", headers=env.h).json()["data"]
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))
    assert any(c["metadata"]["headings"] == ["Billing guide", "Refunds"] for c in chunks)

    hits = env.c.post(
        f"/v1/knowledge-bases/{kb['id']}/search",
        headers=env.h,
        json={"query": "refund requests thirty days", "k": 3},
    ).json()["data"]
    assert "Refund requests" in hits[0]["content"] and hits[0]["title"] == "guide.md"
    assert hits[0]["score"] >= hits[-1]["score"]

    # embedding usage is accounted per batch
    usage = env.c.get("/v1/usage/summary", headers=env.h).json()
    assert usage  # recorded in model_usage


def test_pdf_and_docx_keep_pages_and_headings(env: Env) -> None:
    kb = env.kb()
    pdf = env.upload(
        kb["id"], "manual.pdf", make_pdf(["Page one talks about engines", "Page two covers wheels"])
    )
    docx = env.upload(
        kb["id"], "notes.docx", make_docx([("Heading1", "Notes"), (None, "Meeting about budgets")])
    )
    assert pdf.status_code == docx.status_code == 202
    assert env.work() == 2
    pdf_chunks = env.c.get(f"/v1/documents/{pdf.json()['document']['id']}/chunks", headers=env.h).json()[
        "data"
    ]
    assert {c["page_number"] for c in pdf_chunks} == {1, 2}
    docx_chunks = env.c.get(f"/v1/documents/{docx.json()['document']['id']}/chunks", headers=env.h).json()[
        "data"
    ]
    assert docx_chunks[0]["metadata"]["headings"] == ["Notes"]


def test_duplicate_and_new_version(env: Env) -> None:
    kb = env.kb()
    first = env.upload(kb["id"], "faq.txt", "Shipping takes five days.").json()["document"]
    env.work()
    dup = env.upload(kb["id"], "faq.txt", "Shipping takes five days.")
    assert dup.status_code == 200 and dup.json()["outcome"] == "duplicate"

    v2 = env.upload(kb["id"], "faq.txt", "Shipping takes two days now.")
    assert v2.status_code == 202 and v2.json()["outcome"] == "new_version"
    assert v2.json()["document"]["id"] == first["id"]
    # until v2 is indexed, the v1 chunks remain searchable
    old = env.c.get(f"/v1/documents/{first['id']}/chunks", headers=env.h).json()["data"]
    assert old[0]["document_version"] == 1 and "five" in old[0]["content"]
    env.work()
    doc = env.doc(first["id"])
    assert doc["version"] == 2 and doc["status"] == "indexed" and len(doc["versions"]) == 2
    new = env.c.get(f"/v1/documents/{first['id']}/chunks", headers=env.h).json()["data"]
    assert all(c["document_version"] == 2 for c in new) and "two days" in new[0]["content"]


def test_rejections_write_nothing(env: Env) -> None:
    kb = env.kb()
    assert env.upload(kb["id"], "evil.exe", "MZ").status_code == 415
    assert env.upload(kb["id"], "fake.pdf", "hello").status_code == 415
    assert env.upload(kb["id"], "big.txt", "a" * (1_048_576 + 10)).status_code == 413
    assert env.upload(kb["id"], "empty.txt", "").status_code == 400
    assert env.upload(str(uuid.uuid4()), "a.txt", "x").status_code == 404
    assert env.c.get(f"/v1/knowledge-bases/{kb['id']}/documents", headers=env.h).json()["data"] == []
    assert list((env.storage / "tmp").iterdir()) == []  # temp files are cleaned up


def test_unreadable_document_fails_permanently_without_retry(env: Env) -> None:
    kb = env.kb()
    doc = env.upload(kb["id"], "broken.pdf", b"%PDF-1.4\nthis is not really a pdf").json()["document"]
    assert env.work() == 1  # one attempt only: permanent errors are not retried
    d = env.doc(doc["id"])
    assert d["status"] == "failed" and d["jobs"][0]["status"] == "failed" and d["jobs"][0]["attempts"] == 1
    assert d["error_code"] in ("corrupt_file", "no_text") and "Traceback" not in (d["error_message"] or "")


def test_provider_outage_is_retried_then_succeeds(env: Env) -> None:
    kb = env.kb()
    doc = env.upload(kb["id"], "a.txt", "hello world").json()["document"]
    env.ollama.embed_failures[0] = 1  # the model is "loading" for the first attempt
    assert env.work() == 2  # attempt 1 fails (temporary) and is requeued; attempt 2 succeeds
    d = env.doc(doc["id"])
    assert (
        d["status"] == "indexed" and d["jobs"][0]["attempts"] == 2 and d["jobs"][0]["status"] == "succeeded"
    )


def test_provider_outage_exhausts_attempts(env: Env) -> None:
    kb = env.kb()
    doc = env.upload(kb["id"], "a.txt", "hello world").json()["document"]
    env.ollama.embed_failures[0] = 99
    assert env.work() == 3  # max_attempts
    d = env.doc(doc["id"])
    assert d["status"] == "failed" and d["jobs"][0]["status"] == "failed" and d["error_code"]


def test_reindex_and_delete_remove_everything(env: Env) -> None:
    kb = env.kb()
    doc = env.upload(kb["id"], "a.md", GUIDE).json()["document"]
    env.work()
    assert env.c.post(f"/v1/documents/{doc['id']}/reindex", headers=env.h).status_code == 202
    assert env.doc(doc["id"])["status"] == "pending"
    env.work()
    d = env.doc(doc["id"])
    assert d["status"] == "indexed" and len(d["jobs"]) == 2

    files = [
        p for p in env.storage.rglob("*") if p.is_file() and p.relative_to(env.storage).parts[0] != "tmp"
    ]
    assert len(files) == 1
    assert env.c.delete(f"/v1/documents/{doc['id']}", headers=env.h).status_code == 204
    assert env.c.get(f"/v1/documents/{doc['id']}", headers=env.h).status_code == 404
    assert not files[0].exists()
    assert env.c.delete(f"/v1/knowledge-bases/{kb['id']}", headers=env.h).status_code == 204


def test_tenants_are_isolated(env: Env) -> None:
    kb = env.kb()
    doc = env.upload(kb["id"], "secret.txt", "The launch code is banana.").json()["document"]
    env.work()
    other = env.as_org(new_org())
    assert env.c.get("/v1/knowledge-bases", headers=other).json()["data"] == []
    assert env.c.get(f"/v1/knowledge-bases/{kb['id']}", headers=other).status_code == 404
    assert env.c.get(f"/v1/documents/{doc['id']}", headers=other).status_code == 404
    assert env.c.get(f"/v1/documents/{doc['id']}/chunks", headers=other).status_code == 404
    assert env.c.delete(f"/v1/documents/{doc['id']}", headers=other).status_code == 404
    assert env.upload(kb["id"], "x.txt", "intrusion", headers=other).status_code == 404
    r = env.c.post(f"/v1/knowledge-bases/{kb['id']}/search", headers=other, json={"query": "launch code"})
    assert r.status_code == 404
    assert env.doc(doc["id"])["status"] == "indexed"  # untouched


def test_document_deleted_while_queued_is_skipped(env: Env) -> None:
    kb = env.kb()
    doc = env.upload(kb["id"], "a.txt", "hello").json()["document"]
    assert env.c.delete(f"/v1/documents/{doc['id']}", headers=env.h).status_code == 204
    assert env.work() == 0  # cascade removed the job too


def test_no_database_means_503_not_crash() -> None:
    from tests.fakes import FakeSink, FakeStore

    app = create_app(
        Settings(environment="test"), checks=[], provider_store=FakeStore(), usage_sink=FakeSink()
    )
    with TestClient(app) as c:
        r = c.get("/v1/knowledge-bases", headers={"X-Organization-ID": str(UUID(int=1))})
        assert r.status_code == 503


def test_obsolete_version_never_overwrites_newer_one(env: Env) -> None:
    kb = env.kb()
    doc = env.upload(kb["id"], "f.txt", "version one text").json()["document"]
    env.upload(kb["id"], "f.txt", "version two text")
    env.upload(kb["id"], "f.txt", "version three text")
    assert env.work() == 3
    d = env.doc(doc["id"])
    assert d["version"] == 3 and d["status"] == "indexed"
    assert sorted(j["status"] for j in d["jobs"]) == ["cancelled", "cancelled", "succeeded"]
    chunks = env.c.get(f"/v1/documents/{doc['id']}/chunks", headers=env.h).json()["data"]
    assert [c["content"] for c in chunks] == ["version three text"]


def test_background_worker_picks_up_uploads(tmp_path: Path) -> None:
    import time

    for e in make_env(tmp_path, workers=1, embed_dim=384):
        kb = e.kb()
        doc = e.upload(kb["id"], "live.txt", "processed by the background worker").json()["document"]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and e.doc(doc["id"])["status"] != "indexed":
            time.sleep(0.05)
        assert e.doc(doc["id"])["status"] == "indexed"


def test_stale_running_job_is_recovered(env: Env) -> None:
    assert DB_URL
    kb = env.kb()
    doc = env.upload(kb["id"], "s.txt", "stale job text").json()["document"]
    store = env.c.app.state.ingestion.store  # type: ignore[attr-defined]
    claimed = env.c.portal.call(store.claim_job, "crashed-worker")  # type: ignore[union-attr]
    assert claimed is not None
    with psycopg.connect(DB_URL, autocommit=True) as conn:  # simulate a worker that died long ago
        conn.execute("SELECT set_config('app.current_org', %s, false)", (env.org,))
        conn.execute(
            "UPDATE ingestion_jobs SET heartbeat_at = now() - interval '1 hour' WHERE id = %s",
            (claimed.job_id,),
        )
    assert env.c.portal.call(store.requeue_stale, 60) >= 1  # type: ignore[union-attr]
    assert env.work() == 1
    assert env.doc(doc["id"])["status"] == "indexed"
