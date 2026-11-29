"""Integration: query routing in RAG chat against REAL PostgreSQL (as ragz_app), scripted model."""

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.test_ingestion_db import new_org
from tests.test_rag_db import RagEnv, by_name, make_rag_env

DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]

TRAVEL = """# Travel policy

## Meals

The daily meal allowance is sixty dollars.

## Hotels

Hotels in New York may cost up to two hundred fifty dollars per night.

## VPN

Error GP-4021 means the device certificate expired.
"""
BENEFITS = """# Benefits

## Parental leave

Parents receive sixteen weeks of paid parental leave.
"""


@pytest.fixture
def env(tmp_path: Path) -> Iterator[RagEnv]:
    yield from make_rag_env(tmp_path)


def setup(env: RagEnv, text: str = TRAVEL, name: str = "Docs", filename: str = "travel.md") -> dict[str, Any]:
    kb = env.kb(name)
    assert env.upload(kb["id"], filename, text).status_code == 202
    env.work()
    return kb


def plan_of(evts: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    return dict(by_name(evts, "retrieval")["plan"])


def test_greeting_gets_a_fixed_reply_without_retrieval_or_model(env: RagEnv) -> None:
    kb = setup(env)
    env.model.chats.clear()
    status, evts = env.ask(kb["id"], "Hi there!")
    assert status == 200 and [e for e, _ in evts] == ["retrieval", "delta", "done"]
    assert plan_of(evts)["intent"] == "chitchat" and by_name(evts, "retrieval")["sources"] == []
    done = by_name(evts, "done")
    assert done["intent"] == "chitchat" and done["model_called"] is False and env.model.chats == []
    conv = env.c.get(
        f"/v1/conversations/{by_name(evts, 'retrieval')['conversation_id']}", headers=env.h
    ).json()
    assert conv["messages"][1]["plan"]["intent"] == "chitchat"


def test_identifiers_tilt_retrieval_to_keywords_without_a_model_call(env: RagEnv) -> None:
    kb = setup(env)
    env.model.reply = lambda body: "The certificate expired [S1]."
    _, evts = env.ask(kb["id"], "What does GP-4021 mean?")
    plan = plan_of(evts)
    assert plan["intent"] == "lookup" and plan["strategy"] == "hybrid" and plan["keyword_weight"] == 2.0
    assert plan["source"] == "rules" and "GP-4021" in plan["reason"] and env.model.planner_calls() == []
    assert "certificate expired" in by_name(evts, "retrieval")["sources"][0]["excerpt"]


def test_multi_part_question_is_decomposed_by_the_model(env: RagEnv) -> None:
    kb = setup(env)
    env.model.planner = lambda body: json.dumps(
        {
            "sub_questions": ["What is the daily meal allowance?", "What is the hotel limit in New York?"],
            "rewrites": [],
        }
    )
    env.model.reply = lambda body: "Meals: sixty dollars [S1]. Hotels: two hundred fifty [S2]."
    _, evts = env.ask(kb["id"], "What is the meal allowance and what is the hotel limit in New York?")
    plan = plan_of(evts)
    assert plan["mode"] == "decompose" and plan["source"] == "model" and len(plan["queries"]) == 3
    excerpts = " ".join(s["excerpt"] for s in by_name(evts, "retrieval")["sources"])
    assert "meal allowance" in excerpts and "New York" in excerpts  # evidence for both parts
    prompt = env.model.answer_prompts()[-1]["messages"][-1]["content"]
    assert "several parts" in prompt and "2. What is the hotel limit in New York?" in prompt


def test_unusable_planner_output_falls_back_to_rules(env: RagEnv) -> None:
    kb = setup(env)
    env.model.planner = lambda body: "Sure! Here are some thoughts about your question."
    _, evts = env.ask(kb["id"], "What is the meal allowance? And the hotel limit in New York?")
    plan = plan_of(evts)
    assert plan["source"] == "rules (model output unusable)" and plan["mode"] == "decompose"
    assert plan["sub_questions"] == ["What is the meal allowance?", "the hotel limit in New York?"]
    assert by_name(evts, "done")["status"] == "complete"


def test_planner_failure_never_fails_the_turn(env: RagEnv) -> None:
    kb = setup(env)
    env.model.fail_planner = True  # the planner call gets HTTP 500
    _, evts = env.ask(kb["id"], "Compare the meal allowance and the hotel limit")
    plan = plan_of(evts)
    assert env.model.planner_calls() and plan["source"] == "rules (model output unusable)"
    assert plan["intent"] == "comparison" and by_name(evts, "done")["status"] == "complete"


def test_expand_mode_finds_evidence_only_a_rewrite_matches(env: RagEnv) -> None:
    kb = setup(env)
    # the question shares no words with the document; only the model's rewrite does
    env.model.planner = lambda body: json.dumps(
        {"sub_questions": [], "rewrites": ["parental leave weeks paid"]}
    )
    kb2 = setup(env, BENEFITS, "Benefits", "benefits.md")
    _, off = env.ask(kb2["id"], "How long can new mums and dads stay home?", routing="off")
    assert by_name(off, "done")["status"] == "insufficient_evidence"
    _, expanded = env.ask(kb2["id"], "How long can new mums and dads stay home?", routing="expand")
    plan = plan_of(expanded)
    assert plan["mode"] == "multi_query" and plan["queries"][1] == "parental leave weeks paid"
    assert "sixteen weeks" in by_name(expanded, "retrieval")["sources"][0]["excerpt"]
    assert kb  # the first knowledge base is unrelated and unused


def test_routing_off_behaves_like_v05(env: RagEnv) -> None:
    kb = setup(env)
    _, evts = env.ask(kb["id"], "What is the meal allowance and what is the hotel limit?", routing="off")
    plan = plan_of(evts)
    assert plan["source"] == "off" and plan["queries"] == [
        "What is the meal allowance and what is the hotel limit?"
    ]
    assert env.model.planner_calls() == []


def test_chat_across_several_knowledge_bases(env: RagEnv) -> None:
    travel = setup(env)
    benefits = setup(env, BENEFITS, "Benefits", "benefits.md")
    env.model.reply = lambda body: "Sixteen weeks [S1]."
    _, evts = env.ask(travel["id"], "How many weeks of parental leave?", knowledge_base_ids=[benefits["id"]])
    retrieval = by_name(evts, "retrieval")
    assert [k["name"] for k in retrieval["knowledge_bases"]] == ["Docs", "Benefits"]
    top = retrieval["sources"][0]
    assert top["knowledge_base_name"] == "Benefits" and top["knowledge_base_id"] == benefits["id"]
    prompt = env.model.answer_prompts()[-1]["messages"][-1]["content"]
    assert 'collection="Benefits"' in prompt
    assert by_name(evts, "done")["citations"][0]["knowledge_base_name"] == "Benefits"
    # another organization's knowledge base cannot be added
    other = env.as_org(new_org())
    foreign = env.c.post(
        "/v1/knowledge-bases", headers=other, json={"name": "theirs", "embedding_model": "ollama/all-minilm"}
    ).json()
    assert env.ask(travel["id"], "x", knowledge_base_ids=[foreign["id"]])[0] == 404
    assert env.ask(travel["id"], "x", knowledge_base_ids=["00000000-0000-0000-0000-00000000dead"])[0] == 404


def test_token_budgets_limit_history_and_context(env: RagEnv) -> None:
    kb = setup(env)
    env.model.condense = lambda body: "hotel New York dollars"
    _, first = env.ask(kb["id"], "meal allowance dollars")
    conv = by_name(first, "retrieval")["conversation_id"]
    env.ask(
        kb["id"],
        "hotel New York dollars",
        conversation_id=conv,
        history_budget_tokens=0,
        context_budget_tokens=300,
    )
    final = env.model.answer_prompts()[-1]["messages"]
    assert [m["role"] for m in final] == ["system", "user"]  # no history fits a budget of 0
    env.ask(kb["id"], "hotel New York dollars", conversation_id=conv)
    assert [m["role"] for m in env.model.answer_prompts()[-1]["messages"]][:3] == [
        "system",
        "user",
        "assistant",
    ]


def test_search_preview_can_show_the_routing_plan(env: RagEnv) -> None:
    kb = setup(env)
    env.model.chats.clear()
    url = f"/v1/knowledge-bases/{kb['id']}/search"
    plain = env.c.post(url, headers=env.h, json={"query": "meal allowance? and the hotel limit?"}).json()
    assert "plan" not in plain  # routing defaults to off for search
    rules_only = env.c.post(
        url, headers=env.h, json={"query": "meal allowance? and the hotel limit?", "routing": "auto"}
    ).json()
    assert rules_only["plan"]["source"] == "rules" and rules_only["plan"]["mode"] == "decompose"
    assert env.model.chats == []  # no planner model given: no model call
    env.model.planner = lambda body: json.dumps({"sub_questions": ["meal allowance", "hotel limit New York"]})
    routed = env.c.post(
        url,
        headers=env.h,
        json={
            "query": "meal allowance? and the hotel limit?",
            "routing": "auto",
            "planner_model": "ollama/qwen3:8b",
        },
    ).json()
    assert routed["plan"]["source"] == "model" and routed["searches"] == 3
    assert {"meal", "Hotels"} <= {w for h in routed["data"] for w in h["content"].split()} | {
        h2 for h in routed["data"] for h2 in h["metadata"]["headings"]
    }
    hi = env.c.post(url, headers=env.h, json={"query": "hello", "routing": "auto"}).json()
    assert hi["plan"]["intent"] == "chitchat" and hi["data"] == []
