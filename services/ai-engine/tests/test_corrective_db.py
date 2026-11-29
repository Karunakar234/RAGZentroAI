"""Integration: corrective RAG (grading, retries, coverage, verification, web fallback) on real PostgreSQL."""

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.test_rag_db import RagEnv, ScriptedModel, by_name, make_rag_env

DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]

DOC = """# Handbook

## Meals

The daily meal allowance is sixty dollars for every travelling employee.

## Laptops

Laptops are replaced every three years by the service desk.
"""


class WebServer:
    """SearXNG stand-in (JSON API)."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.queries.append(request.url.params.get("q", ""))
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Mona Lisa - Wikipedia",
                        "url": "https://en.wikipedia.org/wiki/Mona_Lisa",
                        "content": "The Mona Lisa was painted by Leonardo da Vinci.",
                    },
                    {"title": "bad", "url": "javascript:alert(1)", "content": "dropped: not http(s)"},
                ]
            },
        )


class Model(ScriptedModel):
    def __init__(self) -> None:
        super().__init__()
        self.web = WebServer()
        self.extra_hosts = {"search.local": self.web}


@pytest.fixture
def env(tmp_path: Path) -> Iterator[RagEnv]:
    yield from make_rag_env(tmp_path, Model(), web_search_url="http://search.local")


@pytest.fixture
def kb(env: RagEnv) -> dict[str, Any]:
    kb = env.kb()
    assert env.upload(kb["id"], "handbook.md", DOC).status_code == 202
    env.work()
    env.model.chats.clear()
    return kb


def trace(evts: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    return dict(by_name(evts, "retrieval")["corrective"])


def test_strong_evidence_takes_the_fast_path(env: RagEnv, kb: dict[str, Any]) -> None:
    env.model.reply = lambda body: "The daily meal allowance is sixty dollars [S1]."
    _, evts = env.ask(kb["id"], "daily meal allowance sixty dollars travelling employee")
    t = trace(evts)
    assert t["mode"] == "auto" and t["attempts"] == [] and t["dropped"] == [] and t["model_calls"] == 0
    assert env.model.calls("You check search results") == []  # scores were enough: no grader call
    assert by_name(evts, "retrieval")["sources"][0]["grade"].startswith("relevant (score:")


def test_borderline_passages_are_graded_and_irrelevant_ones_dropped(env: RagEnv, kb: dict[str, Any]) -> None:
    def grader(body: dict[str, Any]) -> str:
        passages = body["messages"][1]["content"].split('<passage n="')[1:]
        return json.dumps({"relevant": ["meal" in p for p in passages]})

    env.model.grader = grader
    env.model.reply = lambda body: "Sixty dollars a day [S1]."
    # each chunk contains half of the query terms: evidence, but not strong enough to skip grading
    _, evts = env.ask(kb["id"], "meal laptops")
    t = trace(evts)
    assert t["model_calls"] == 1 and len(env.model.calls("You check search results")) == 1
    assert [d["reason"] for d in t["dropped"]] == ["judged irrelevant by the model"]
    sources = by_name(evts, "retrieval")["sources"]
    assert len(sources) == 1 and "meal" in sources[0]["excerpt"] and "model" in sources[0]["grade"]


def test_retry_finds_evidence_with_a_rewritten_query(env: RagEnv, kb: dict[str, Any]) -> None:
    env.model.rewriter = lambda body: "laptops replaced years"
    env.model.reply = lambda body: "Every three years [S1]."
    _, evts = env.ask(kb["id"], "How often do we get new computers?")
    t = trace(evts)
    assert t["attempts"] == [{"attempt": 1, "queries": ["laptops replaced years"], "found": 1}]
    source = by_name(evts, "retrieval")["sources"][0]
    assert "three years" in source["excerpt"] and "found by retry" in source["grade"]
    assert by_name(evts, "done")["status"] == "complete"


def test_retry_results_need_model_confirmation(env: RagEnv, kb: dict[str, Any]) -> None:
    env.model.rewriter = lambda body: "laptops replaced years"
    env.model.grader = lambda body: json.dumps(
        {"relevant": [False] * body["messages"][1]["content"].count("<passage n=")}
    )
    _, evts = env.ask(kb["id"], "How often do we get new computers?")
    t = trace(evts)
    assert t["attempts"][0]["found"] == 0
    assert by_name(evts, "done")["status"] == "insufficient_evidence" and env.model.answer_prompts() == []


def test_retries_are_bounded(env: RagEnv, kb: dict[str, Any]) -> None:
    n = {"i": 0}

    def rewriter(body: dict[str, Any]) -> str:
        n["i"] += 1
        return f"zebra unicorn {n['i']}"  # never finds anything

    env.model.rewriter = rewriter
    _, evts = env.ask(kb["id"], "Who painted the Mona Lisa?", max_retries=2)
    assert len(trace(evts)["attempts"]) == 2 and n["i"] == 2
    _, evts0 = env.ask(kb["id"], "Who painted the Mona Lisa?", max_retries=0)
    assert trace(evts0)["attempts"] == []


def test_uncovered_sub_questions_are_named_in_the_prompt(env: RagEnv, kb: dict[str, Any]) -> None:
    env.model.planner = lambda body: json.dumps(
        {"sub_questions": ["daily meal allowance", "parking reimbursement rules"], "rewrites": []}
    )
    env.model.rewriter = lambda body: "parking garage fees"  # still nothing about parking
    env.model.reply = lambda body: "Meals are sixty dollars [S1]; the documents do not cover parking."
    _, evts = env.ask(
        kb["id"], "What is the daily meal allowance and what are the parking reimbursement rules?"
    )
    t = trace(evts)
    assert t["uncovered"] == ["parking reimbursement rules"]
    prompt = env.model.answer_prompts()[-1]["messages"][-1]["content"]
    assert "No passages were found for: parking reimbursement rules" in prompt


def test_verification_flags_unsupported_and_uncited_claims(env: RagEnv, kb: dict[str, Any]) -> None:
    env.model.reply = lambda body: (
        "The daily meal allowance is sixty dollars [S1]. "
        "Employees also receive free gym memberships and unlimited taxi rides [S1]. "
        "Remember that alcohol purchases always require a manager signature beforehand."
    )
    _, evts = env.ask(kb["id"], "daily meal allowance sixty dollars travelling employee")
    v = by_name(evts, "done")["verification"]
    assert v["method"] == "lexical" and v["checked"] == 2 and v["supported"] == 1
    verdicts = {c["sentence"][:20]: c["verdict"] for c in v["claims"]}
    assert verdicts["The daily meal allow"] == "supported"
    assert verdicts["Employees also recei"] == "unsupported"
    assert verdicts["Remember that alcoho"] == "uncited"
    conv = env.c.get(
        f"/v1/conversations/{by_name(evts, 'retrieval')['conversation_id']}", headers=env.h
    ).json()
    assert conv["messages"][1]["plan"]["verification"]["supported"] == 1  # stored with the answer


def test_model_verification_rechecks_weak_claims(env: RagEnv, kb: dict[str, Any]) -> None:
    env.model.reply = lambda body: (
        "Staff can spend 60 USD per day on food [S1]."
    )  # paraphrase: no shared words
    _, evts = env.ask(kb["id"], "daily meal allowance sixty dollars travelling employee", verify="model")
    claim = by_name(evts, "done")["verification"]["claims"][0]
    assert claim["verdict"] == "supported" and claim["by"] == "model"
    assert env.model.calls("You check an answer against its sources")
    _, off = env.ask(kb["id"], "daily meal allowance sixty dollars travelling employee", verify="off")
    assert by_name(off, "done")["verification"] is None


def test_web_fallback_is_opt_in_and_labelled(env: RagEnv, kb: dict[str, Any]) -> None:
    _, no_web = env.ask(kb["id"], "Who painted the Mona Lisa?")
    assert by_name(no_web, "done")["status"] == "insufficient_evidence" and env.model.web.queries == []
    env.model.reply = lambda body: "According to the web, Leonardo da Vinci painted it [W1]."
    _, evts = env.ask(kb["id"], "Who painted the Mona Lisa?", web_fallback=True)
    sources = by_name(evts, "retrieval")["sources"]
    assert [(s["source"], s["kind"]) for s in sources] == [("W1", "web")]  # the javascript: link was dropped
    assert sources[0]["url"] == "https://en.wikipedia.org/wiki/Mona_Lisa"
    assert trace(evts)["web"] == {"used": True, "results": 1}
    done = by_name(evts, "done")
    assert done["used_web"] is True and done["citations"][0]["source"] == "W1"
    prompt = env.model.answer_prompts()[-1]["messages"][-1]["content"]
    assert 'kind="web"' in prompt and "WEB SEARCH RESULTS" in prompt


def test_web_fallback_needs_server_configuration(tmp_path: Path) -> None:
    for e in make_rag_env(tmp_path, Model()):  # no web_search_url
        kb = e.kb()
        e.upload(kb["id"], "handbook.md", DOC)
        e.work()
        _, evts = e.ask(kb["id"], "Who painted the Mona Lisa?", web_fallback=True)
        assert by_name(evts, "done")["status"] == "insufficient_evidence" and e.model.web.queries == []


def test_corrective_off_skips_every_step(env: RagEnv, kb: dict[str, Any]) -> None:
    env.model.rewriter = lambda body: "laptops replaced years"
    _, evts = env.ask(kb["id"], "How often do we get new computers?", corrective="off")
    t = trace(evts)
    assert t["mode"] == "off" and t["attempts"] == [] and env.model.calls("A document search") == []
