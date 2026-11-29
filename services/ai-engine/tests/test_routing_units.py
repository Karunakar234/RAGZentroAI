"""Unit tests: rule-based query analysis, planner parsing, token budgets, multi-list fusion."""

import pytest

from ai_engine.rag.prompt import Source, build_messages, fit_sources
from ai_engine.retrieval.fusion import fuse_lists
from ai_engine.routing.budget import estimate_tokens, fit_history
from ai_engine.routing.planner import parse_planner, rule_sub_questions
from ai_engine.routing.rules import analyze


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Hi!", "chitchat"),
        ("thanks so much", "chitchat"),
        ("Good morning", "chitchat"),
        ("Hi, what is the refund policy?", "lookup"),  # a greeting plus a real question is not chitchat
        ("How long are backups kept?", "lookup"),
        ("What does GP-4021 mean?", "lookup"),
        ("What is the meal allowance? And the hotel limit?", "multi_part"),
        ("what is the meal allowance and how long do I have to submit receipts", "multi_part"),
        ("Compare the Starter and Team plans", "comparison"),
        ("Starter vs Team?", "comparison"),
        ("What is the difference between SEV-1 and SEV-3?", "comparison"),
        ("Is Bitwarden or 1Password approved?", "lookup"),
    ],
)
def test_intents(question: str, intent: str) -> None:
    assert analyze(question).intent == intent


def test_identifiers_parts_and_entities() -> None:
    assert analyze('Fix E-4021 on v2.5 for ticket #12345, see "device cert"').identifiers == [
        "E-4021",
        "v2.5",
        "#12345",
        "device cert",
    ]
    assert analyze("What is the meal allowance? And the hotel limit?").parts == [
        "What is the meal allowance?",
        "the hotel limit?",
    ]
    assert analyze("What is the difference between SEV-1 and SEV-3?").entities == ["SEV-1", "SEV-3"]
    assert analyze("plain words only").identifiers == []


def test_rule_sub_questions() -> None:
    assert rule_sub_questions(analyze("Compare the Starter plan and the Team plan")) == [
        "What is the Starter plan?",
        "What is the Team plan?",
    ]
    assert rule_sub_questions(analyze("How long are backups kept?")) == []


def test_planner_output_is_validated_and_bounded() -> None:
    raw = (
        '<think>x</think> {"sub_questions": ["A one?", "a one?", "B two?", "", 7, "C?", "D four?", "E five?",'
        ' "F six?"], "rewrites": ["the question", "r1 words", "r2 words", "r3 words", "r4 words"]}'
    )
    subs, rewrites = parse_planner(raw, "The question")  # type: ignore[misc]
    assert subs == ["A one?", "B two?", "D four?", "E five?"]  # deduplicated, too-short dropped, max 4
    assert rewrites == ["r1 words", "r2 words", "r3 words"]  # the question itself excluded, max 3
    assert parse_planner("no json here", "q") is None
    assert parse_planner('{"sub_questions": "not a list"}', "q") == ([], [])


def test_history_budget() -> None:
    msgs = [
        {"role": "user", "content": "q" * 400},
        {"role": "assistant", "content": "a" * 400},
        {"role": "user", "content": "q2"},
        {"role": "assistant", "content": "a2"},
    ]
    assert fit_history(msgs, 0) == []
    assert [m["content"] for m in fit_history(msgs, 20)] == ["q2", "a2"]
    assert len(fit_history(msgs, 10_000)) == 4
    # an answer whose question did not fit is dropped (history never starts with an orphan answer)
    assert fit_history([{"role": "assistant", "content": "a"}, {"role": "user", "content": "q"}], 100) == [
        {"role": "user", "content": "q"}
    ]
    long = fit_history([{"role": "user", "content": "x" * 10_000}], 5000, max_message_tokens=100)
    assert estimate_tokens(long[0]["content"]) <= 102


def src(i: int, chars: int) -> Source:
    return Source(f"S{i}", "c", "d", 1, "Doc", i, None, [], "w" * chars, 1.0)


def test_context_budget_keeps_whole_sources() -> None:
    sources = [src(1, 800), src(2, 800), src(3, 800)]
    assert [s.id for s in fit_sources(sources, 500)] == ["S1", "S2"]
    assert [s.id for s in fit_sources(sources, 10)] == ["S1"]  # always at least one


def test_sub_questions_are_listed_in_the_prompt() -> None:
    msgs = build_messages("q?", [src(1, 10)], [], 1000, sub_questions=["first?", "second?"])
    assert "1. first?\n2. second?" in msgs[-1]["content"] and "say which parts" in msgs[-1]["content"]


def test_fuse_lists_boosts_chunks_found_by_several_queries() -> None:
    lists = [
        [{"id": "a", "vector_score": 0.4, "keyword_coverage": None}, {"id": "b", "vector_score": 0.3}],
        [{"id": "b", "vector_score": 0.6, "keyword_coverage": 1.0}, {"id": "c", "vector_score": 0.2}],
    ]
    fused = fuse_lists(lists, 10)
    assert [h["id"] for h in fused] == ["b", "a", "c"]
    b = fused[0]
    assert b["matched_queries"] == [0, 1] and b["vector_score"] == 0.6 and b["keyword_coverage"] == 1.0
    assert len(fuse_lists(lists, 2)) == 2
