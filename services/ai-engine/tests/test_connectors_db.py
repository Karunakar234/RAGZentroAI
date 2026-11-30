"""Integration (v0.12 connectors) against REAL PostgreSQL as ragz_app: web crawling, GitHub and local
folders sync into a knowledge base as versioned documents, are indexed by the real worker, re-sync
incrementally, propagate deletions, show their source in citations, and stay tenant-isolated.
Fake: the web sites, the GitHub API and the model server."""

import base64
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.test_ingestion_db import new_org
from tests.test_rag_db import DB_URL, RagEnv, ScriptedModel, by_name, make_rag_env

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]


class Site:
    """A small web site: pages by path, a robots.txt, request log."""

    def __init__(self) -> None:
        self.pages: dict[str, tuple[str, str]] = {
            "/robots.txt": ("text/plain", "User-agent: *\nDisallow: /private/\n"),
            "/docs/": (
                "text/html",
                '<h1>Docs</h1><p>Welcome to the handbook.</p><a href="/docs/refunds">Refunds</a>'
                '<a href="/private/salaries">Salaries</a><a href="https://elsewhere.test/x">Off site</a>'
                '<a href="/docs/logo.png">logo</a><a href="/docs/old">old</a>',
            ),
            "/docs/refunds": (
                "text/html",
                "<h1>Refunds</h1><p>Refund requests must be made within thirty days.</p>",
            ),
            "/docs/logo.png": ("image/png", "PNG"),
            "/docs/old": ("text/html", "<h1>Old</h1><p>An old page about the legacy portal.</p>"),
            "/private/salaries": ("text/html", "<p>secret salaries</p>"),
        }
        self.log: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.log.append(request.url.path)
        if request.url.path == "/moved":
            return httpx.Response(301, headers={"location": "http://169.254.169.254/latest/meta-data"})
        page = self.pages.get(request.url.path)
        if page is None:
            return httpx.Response(404, text="not found")
        return httpx.Response(200, content=page[1].encode(), headers={"content-type": page[0]})


class GitHub:
    def __init__(self) -> None:
        self.files = {
            "README.md": "# Project\n\nInstall with make.",
            "docs/guide.md": "# Guide\n\nRun the tests.",
            "src/main.py": "print('x')",
        }
        self.blob_calls: list[str] = []
        self.auth: list[str | None] = []

    @staticmethod
    def sha(text: str) -> str:
        return hashlib.sha1(text.encode()).hexdigest()  # noqa: S324 - git blob ids, not security

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.auth.append(request.headers.get("authorization"))
        path = request.url.path
        if path == "/repos/acme/handbook":
            return httpx.Response(200, json={"default_branch": "main"})
        if path == "/repos/acme/handbook/git/trees/main":
            tree = [
                {"path": p, "type": "blob", "sha": self.sha(t), "size": len(t)} for p, t in self.files.items()
            ]
            return httpx.Response(
                200, json={"tree": [*tree, {"path": "docs", "type": "tree", "sha": "0" * 40}]}
            )
        if path.startswith("/repos/acme/handbook/git/blobs/"):
            sha = path.rsplit("/", 1)[-1]
            self.blob_calls.append(sha)
            text = next(t for t in self.files.values() if self.sha(t) == sha)
            return httpx.Response(
                200, json={"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}
            )
        if path.startswith("/repos/acme/private"):
            return httpx.Response(404, json={"message": "Not Found"})
        return httpx.Response(404)


class ConnEnv(RagEnv):
    site: Site
    github: GitHub

    def connector(
        self, kb_id: str, kind: str, config: dict[str, Any], name: str = "src", **extra: Any
    ) -> Any:
        return self.c.post(
            f"/v1/knowledge-bases/{kb_id}/connectors",
            headers=self.h,
            json={"name": name, "kind": kind, "config": config, **extra},
        )

    def sync(self, connector_id: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        r = self.c.post(
            f"/v1/connectors/{connector_id}/sync", headers=headers or self.h, params={"wait": "true"}
        )
        assert r.status_code == 200, r.text
        self.work()
        return dict(r.json())

    def docs(self, kb_id: str) -> dict[str, dict[str, Any]]:
        return {
            d["title"]: d
            for d in self.c.get(f"/v1/knowledge-bases/{kb_id}/documents", headers=self.h).json()["data"]
        }


@pytest.fixture
def env(tmp_path: Path) -> Iterator[ConnEnv]:
    model = ScriptedModel()
    site, github = Site(), GitHub()
    model.extra_hosts = {"docs.example.test": site, "api.github.test": github}  # type: ignore[attr-defined]
    share = tmp_path / "share"
    (share / "policies").mkdir(parents=True)
    (share / "policies" / "travel.md").write_text("# Travel\n\nBook trains, not planes, under 500 km.")
    (share / "notes.txt").write_text("Desk booking opens on Mondays.")
    for e in make_rag_env(
        tmp_path,
        model,
        github_api_url="https://api.github.test",
        connector_folder_roots=json.dumps([str(share)]),
    ):
        e.__class__ = ConnEnv
        e.site, e.github = site, github  # type: ignore[attr-defined]
        e.share = share  # type: ignore[attr-defined]
        yield e  # type: ignore[misc]


def test_web_crawl_respects_scope_and_robots_and_syncs_incrementally(env: ConnEnv) -> None:
    kb = env.kb()
    r = env.connector(
        kb["id"],
        "web",
        {"start_urls": ["https://docs.example.test/docs/"], "max_depth": 2, "delay_seconds": 0},
    )
    assert r.status_code == 201, r.text
    con = r.json()
    run = env.sync(con["id"])
    assert run["status"] == "succeeded" and run["counts"]["added"] == 3 and run["counts"]["failed"] == 0
    docs = env.docs(kb["id"])
    assert sorted(docs) == [
        "docs.example.test/docs.html",
        "docs.example.test/docs/old.html",
        "docs.example.test/docs/refunds.html",
    ]
    assert all(d["status"] == "indexed" for d in docs.values())
    assert (
        docs["docs.example.test/docs/refunds.html"]["source_uri"] == "https://docs.example.test/docs/refunds"
    )
    assert "/private/salaries" not in env.site.log  # robots.txt
    assert "/docs/logo.png" in env.site.log and not any(t.endswith(".png") for t in docs)  # fetched, not kept

    # citations link to the page
    _, evts = env.ask(kb["id"], "How long do I have for refund requests?", corrective="off", routing="off")
    refunds = next(s for s in by_name(evts, "retrieval")["sources"] if "refunds" in s["title"])
    assert refunds["url"] == "https://docs.example.test/docs/refunds"

    # unchanged → nothing re-ingested; changed → new version; removed → document deleted
    assert env.sync(con["id"])["counts"] == {
        "added": 0,
        "updated": 0,
        "unchanged": 3,
        "deleted": 0,
        "skipped": 0,
        "failed": 0,
    }
    env.site.pages["/docs/refunds"] = (
        "text/html",
        "<h1>Refunds</h1><p>Refund requests must be made within sixty days.</p>",
    )
    env.site.pages["/docs/"] = (
        "text/html",
        env.site.pages["/docs/"][1].replace('<a href="/docs/old">old</a>', ""),
    )
    counts = env.sync(con["id"])["counts"]
    assert counts["updated"] == 2 and counts["deleted"] == 1 and counts["unchanged"] == 0
    docs = env.docs(kb["id"])
    assert (
        "docs.example.test/docs/old.html" not in docs
        and docs["docs.example.test/docs/refunds.html"]["version"] == 2
    )
    detail = env.c.get(f"/v1/connectors/{con['id']}", headers=env.h).json()
    assert [s["status"] for s in detail["syncs"]] == ["succeeded"] * 3


def test_web_redirects_and_addresses_are_guarded(env: ConnEnv) -> None:
    kb = env.kb()
    env.site.pages["/docs/"] = ("text/html", '<a href="/moved">moved</a>')
    con = env.connector(
        kb["id"], "web", {"start_urls": ["https://docs.example.test/docs/"], "delay_seconds": 0}
    ).json()
    run = env.sync(con["id"])
    assert (
        run["status"] == "succeeded" and run["counts"]["failed"] == 1
    )  # the redirect left the allowed sites
    items = env.c.get(f"/v1/connectors/{con['id']}/items", headers=env.h).json()["data"]
    moved = next(i for i in items if i["external_id"].endswith("/moved"))
    assert moved["status"] == "failed" and "outside the allowed sites" in moved["detail"]
    bad = env.connector(kb["id"], "web", {"start_urls": ["file:///etc/passwd"]}, name="bad")
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_config"


def test_github_sync_skips_unchanged_blobs_and_keeps_the_token_secret(env: ConnEnv) -> None:
    kb = env.kb()
    r = env.connector(
        kb["id"],
        "github",
        {"repository": "acme/handbook", "extensions": [".md"]},
        credential="ghp_supersecrettoken123",
    )
    assert r.status_code == 201 and "supersecret" not in r.text and r.json()["credential_hint"] == "…n123"
    con = r.json()
    run = env.sync(con["id"])
    assert run["counts"]["added"] == 2 and len(env.github.blob_calls) == 2
    assert set(env.github.auth) == {"Bearer ghp_supersecrettoken123"}
    docs = env.docs(kb["id"])
    assert sorted(docs) == ["README.md", "docs/guide.md"]
    assert docs["docs/guide.md"]["source_uri"] == "https://github.com/acme/handbook/blob/main/docs/guide.md"

    assert (
        env.sync(con["id"])["counts"]["unchanged"] == 2 and len(env.github.blob_calls) == 2
    )  # not downloaded
    env.github.files["docs/guide.md"] = "# Guide\n\nRun the tests twice."
    del env.github.files["README.md"]
    counts = env.sync(con["id"])["counts"]
    assert counts["updated"] == 1 and counts["deleted"] == 1 and len(env.github.blob_calls) == 3
    assert sorted(env.docs(kb["id"])) == ["docs/guide.md"]
    assert "supersecret" not in env.c.get(f"/v1/knowledge-bases/{kb['id']}/connectors", headers=env.h).text

    missing = env.connector(kb["id"], "github", {"repository": "acme/private"}, name="private").json()
    run = env.sync(missing["id"])
    assert run["status"] == "failed" and run["error_code"] == "not_found"
    assert sorted(env.docs(kb["id"])) == ["docs/guide.md"]  # a failed listing deletes nothing


def test_folder_sync_reads_only_the_shared_root(env: ConnEnv, tmp_path: Path) -> None:
    kb = env.kb()
    share: Path = env.share  # type: ignore[attr-defined]
    assert env.c.get("/v1/connector-options", headers=env.h).json()["folder_roots"] == [str(share.resolve())]
    for cfg in [{"root": str(tmp_path)}, {"root": str(share), "subdirectory": "../.."}]:
        r = env.connector(kb["id"], "folder", cfg, name=str(len(cfg)))
        assert r.status_code == 400 and r.json()["code"] in ("forbidden_folder", "invalid_config")
    con = env.connector(kb["id"], "folder", {"root": str(share)}).json()
    assert env.sync(con["id"])["counts"]["added"] == 2
    assert sorted(env.docs(kb["id"])) == ["notes.txt", "policies/travel.md"]
    (share / "notes.txt").unlink()
    (share / "policies" / "travel.md").write_text("# Travel\n\nBook trains under 700 km.")
    counts = env.sync(con["id"])["counts"]
    assert counts["deleted"] == 1 and counts["updated"] == 1


def test_one_sync_at_a_time_tenants_and_deleting_a_connector(env: ConnEnv) -> None:
    kb = env.kb()
    share: Path = env.share  # type: ignore[attr-defined]
    con = env.connector(kb["id"], "folder", {"root": str(share)}).json()
    env.sync(con["id"])
    other = {"X-Organization-ID": new_org()}
    assert env.c.get(f"/v1/knowledge-bases/{kb['id']}/connectors", headers=other).status_code == 404
    assert env.c.get(f"/v1/connectors/{con['id']}", headers=other).status_code == 404
    assert env.c.post(f"/v1/connectors/{con['id']}/sync", headers=other).status_code == 404
    assert env.c.delete(f"/v1/connectors/{con['id']}", headers=other).status_code == 404

    import psycopg

    assert DB_URL
    with psycopg.connect(DB_URL, autocommit=True) as conn:  # simulate a sync already running
        conn.execute("SELECT set_config('app.current_org', %s, false)", (env.org,))
        conn.execute(
            "INSERT INTO connector_syncs (organization_id, connector_id) VALUES (%s, %s)",
            (env.org, con["id"]),
        )
    r = env.c.post(f"/v1/connectors/{con['id']}/sync", headers=env.h)
    assert r.status_code == 409 and r.json()["code"] == "sync_running"

    r = env.c.delete(f"/v1/connectors/{con['id']}", headers=env.h, params={"delete_documents": "true"})
    assert r.status_code == 204 and env.docs(kb["id"]) == {}
