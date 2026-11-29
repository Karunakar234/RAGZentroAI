"""The optional Neo4j traversal backend.

Unit part (always runs): HTTP Query API parsing, error handling, the parameters every statement is scoped
with, and the PostgreSQL fallback. Integration part: a REAL Neo4j (CI's ai-engine job runs one) plus REAL
PostgreSQL; skipped unless RAGZ_TEST_NEO4J_URL is set.
"""

import asyncio
import functools
import json
import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from ai_engine.graph.neo4j import GraphMirror, Neo4jError, Neo4jGraph
from ai_engine.graph.retrieve import GraphRetriever

NEO4J_URL = os.getenv("RAGZ_TEST_NEO4J_URL")
NEO4J_PASSWORD = os.getenv("RAGZ_TEST_NEO4J_PASSWORD", "ragz-test-password")


def graph_with(handler: Any) -> tuple[Neo4jGraph, list[dict[str, Any]]]:
    sent: list[dict[str, Any]] = []

    def transport(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append({"url": str(request.url), "auth": request.headers.get("authorization"), **body})
        return handler(body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(transport))
    return Neo4jGraph("http://neo4j.local:7474/", "neo4j", "pw", "neo4j", client), sent


def test_query_maps_fields_to_rows_and_sends_scoped_parameters() -> None:
    g, sent = graph_with(
        lambda body: httpx.Response(
            202,
            json={
                "data": {
                    "fields": ["id", "name", "normalized", "type"],
                    "values": [[str(uuid.UUID(int=1)), "Project Falcon", "project falcon", "project"]],
                }
            },
        )
    )
    org, kb = uuid.uuid4(), uuid.uuid4()
    rows = asyncio.run(g.link(org, kb, "who owns project falcon"))
    assert rows == [
        {"id": uuid.UUID(int=1), "name": "Project Falcon", "normalized": "project falcon", "type": "project"}
    ]
    assert sent[0]["url"] == "http://neo4j.local:7474/db/neo4j/query/v2"
    assert sent[0]["auth"].startswith("Basic ")
    assert sent[0]["parameters"] == {
        "org": str(org),
        "kb": str(kb),
        "q": " who owns project falcon ",
        "limit": 10,
    }
    assert "$org" in sent[0]["statement"] and "$kb" in sent[0]["statement"]


def test_every_replace_statement_is_scoped_to_org_and_kb() -> None:
    g, sent = graph_with(lambda body: httpx.Response(202, json={"data": {"fields": [], "values": []}}))
    org, kb = uuid.uuid4(), uuid.uuid4()
    e1, e2 = uuid.uuid4(), uuid.uuid4()
    asyncio.run(
        g.replace(
            org,
            kb,
            [
                {"id": e1, "name": "A", "normalized": "a", "type": "team"},
                {"id": e2, "name": "B", "normalized": "b", "type": "project"},
            ],
            [
                {
                    "id": uuid.uuid4(),
                    "source_id": e1,
                    "target_id": e2,
                    "type": "owns",
                    "chunk_ids": [uuid.uuid4()],
                }
            ],
        )
    )
    assert len(sent) == 3  # delete the old copy, create entities, create relations
    for call in sent:
        assert call["parameters"]["org"] == str(org) and call["parameters"]["kb"] == str(kb)
        assert "org: $org" in call["statement"] and "kb: $kb" in call["statement"]


@pytest.mark.parametrize(
    "response",
    [httpx.Response(500, json={}), httpx.Response(202, json={"errors": [{"message": "boom"}]})],
)
def test_query_errors_become_neo4j_errors(response: httpx.Response) -> None:
    g, _ = graph_with(lambda body: response)
    with pytest.raises(Neo4jError):
        asyncio.run(g.query("RETURN 1"))


def test_unreachable_neo4j_is_an_error_and_the_mirror_swallows_it() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    g = Neo4jGraph(
        "http://neo4j.local", "neo4j", "pw", "neo4j", httpx.AsyncClient(transport=httpx.MockTransport(down))
    )
    with pytest.raises(Neo4jError):
        asyncio.run(g.query("RETURN 1"))

    class Store:
        async def export(self, org: Any, kb: Any) -> tuple[list[Any], list[Any]]:
            return [], []

    mirror = GraphMirror(Store(), g)
    assert asyncio.run(mirror.sync(uuid.uuid4(), uuid.uuid4())) is False
    asyncio.run(mirror.drop(uuid.uuid4(), uuid.uuid4()))  # no exception


def test_retrieval_falls_back_to_postgres_when_neo4j_fails() -> None:
    class Failing:
        async def link(self, *a: Any) -> list[Any]:
            raise Neo4jError("down")

    class Store:
        async def link(self, *a: Any) -> list[Any]:
            return []

    r = GraphRetriever(Store(), Failing())  # type: ignore[arg-type]
    result = asyncio.run(r.search(uuid.uuid4(), {"id": uuid.uuid4()}, "who owns project falcon", 5))
    assert result.backend == "postgres" and result.hits == []


# ------------------------------------------------------------------ real Neo4j + PostgreSQL
needs_neo4j = pytest.mark.skipif(
    not (NEO4J_URL and os.getenv("RAGZ_TEST_DATABASE_URL")),
    reason="needs RAGZ_TEST_NEO4J_URL and RAGZ_TEST_DATABASE_URL",
)


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Any]:
    from tests.test_graph_db import GraphEnv, GraphModel
    from tests.test_rag_db import make_rag_env

    for e in make_rag_env(tmp_path, GraphModel(), neo4j_url=NEO4J_URL, neo4j_password=NEO4J_PASSWORD):
        e.__class__ = GraphEnv
        yield e


def neo4j_count(env: Any, org: str, kb: str) -> int:
    g = env.c.app.state.graph_neo4j
    rows = env.c.portal.call(
        functools.partial(
            g.query, "MATCH (e:Entity {org: $org, kb: $kb}) RETURN count(e) AS n", org=org, kb=kb
        )
    )
    return int(rows[0]["n"])


@pytest.mark.integration
@needs_neo4j
def test_neo4j_mirror_answers_graph_search_like_postgres(env: Any) -> None:
    from tests.test_graph_db import PROJECTS, TEAMS, UNRELATED

    kb = env.graph_kb(("projects.md", PROJECTS), ("teams.md", TEAMS), ("cafeteria.md", UNRELATED))
    assert neo4j_count(env, env.org, kb["id"]) == 4
    result = env.search(kb["id"], "Who manages the team that owns Project Falcon?", strategy="graph")
    assert result["graph_backend"] == "neo4j"
    teams = next(h for h in result["data"] if h["title"] == "teams.md")
    assert teams["graph_score"] == 0.7 and "Priya Nair —manages→ Data Platform Team" in teams["graph_facts"]

    # same answer as the PostgreSQL path
    env.c.app.state.ingestion.retriever.graph.traversal = None
    pg = env.search(kb["id"], "Who manages the team that owns Project Falcon?", strategy="graph")
    assert pg["graph_backend"] == "postgres"
    assert [(h["id"], h["graph_score"]) for h in pg["data"]] == [
        (h["id"], h["graph_score"]) for h in result["data"]
    ]


@pytest.mark.integration
@needs_neo4j
def test_neo4j_mirror_is_tenant_scoped_and_follows_deletes(env: Any) -> None:
    from tests.test_graph_db import PROJECTS, TEAMS
    from tests.test_ingestion_db import new_org

    kb = env.graph_kb(("projects.md", PROJECTS), ("teams.md", TEAMS))
    mine = env.org
    # another tenant with the same entity names gets its own, separate copy
    env.org = new_org()
    env.h = {"X-Organization-ID": env.org}
    other = env.graph_kb(("projects.md", PROJECTS), name="Other")
    assert neo4j_count(env, env.org, other["id"]) == 2
    result = env.search(other["id"], "Who manages the team that owns Project Falcon?", strategy="graph")
    assert result["graph_backend"] == "neo4j"
    assert {h["title"] for h in result["data"] if h["graph_score"]} == {
        "projects.md"
    }  # never the other tenant's
    assert neo4j_count(env, mine, kb["id"]) == 4

    env.org, env.h = mine, {"X-Organization-ID": mine}
    docs = env.get(f"/v1/knowledge-bases/{kb['id']}/documents")["data"]
    teams = next(d for d in docs if d["title"] == "teams.md")
    assert env.c.delete(f"/v1/documents/{teams['id']}", headers=env.h).status_code == 204
    assert neo4j_count(env, mine, kb["id"]) == 2
    assert env.c.delete(f"/v1/knowledge-bases/{kb['id']}", headers=env.h).status_code == 204
    assert neo4j_count(env, mine, kb["id"]) == 0
