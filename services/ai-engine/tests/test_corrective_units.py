"""Unit tests: grading thresholds and parsing, answer verification, web search client."""

import asyncio

import httpx
import pytest

from ai_engine.corrective.grading import parse_flags, score_grade
from ai_engine.corrective.verify import content_words, lexical_support, split_sentences, verify
from ai_engine.corrective.web import SearxngSearch, WebSearchError


def test_score_grades() -> None:
    assert score_grade({"vector_score": 0.62, "keyword_coverage": None}).verdict == "relevant"  # type: ignore[union-attr]
    assert score_grade({"vector_score": None, "keyword_coverage": 0.8}).verdict == "relevant"  # type: ignore[union-attr]
    assert (
        score_grade({"vector_score": 0.3, "keyword_coverage": 0.5}) is None
    )  # borderline: needs a closer look


@pytest.mark.parametrize(
    ("text", "n", "expected"),
    [
        ('{"relevant": [true, false]}', 2, [True, False]),
        ('<think>…</think>{"supported": [1, 0, 1]}', 3, [True, False, True]),
        ('["yes", "no"]', 2, [True, False]),
        ('{"relevant": [true]}', 2, None),
        ('{"relevant": [true, "maybe"]}', 2, None),
        ("all relevant!", 1, None),
    ],
)
def test_parse_flags(text: str, n: int, expected: list[bool] | None) -> None:
    assert parse_flags(text, n) == expected


def test_sentence_split_and_content_words() -> None:
    assert split_sentences("One [S1]. Two is here! Three?\nFour") == [
        "One [S1].",
        "Two is here!",
        "Three?",
        "Four",
    ]
    assert split_sentences("Costs 2.5 dollars. Done.") == ["Costs 2.5 dollars.", "Done."]
    assert content_words("The allowance is 60 dollars for the trip") == ["allowance", "dollars", "trip"]


def test_lexical_support() -> None:
    src = "The daily meal allowance is sixty dollars for travelling employees."
    assert lexical_support("The meal allowance is sixty dollars a day [S1].", src) == pytest.approx(
        0.8
    )  # 4 of 5 content words
    assert lexical_support("Employees get free gym memberships [S1].", src) == pytest.approx(
        0.2
    )  # only "employees" is in the source
    assert lexical_support("Yes [S1].", src) is None  # too short to judge


def test_verify_without_model_calls() -> None:
    result = asyncio.run(
        verify(
            None,
            None,
            "Meals cost sixty dollars daily [S1]. Unrelated claim about rockets launching tomorrow [S9].",  # type: ignore[arg-type]
            {"S1": "The daily meal allowance is sixty dollars."},
            "lexical",
            None,
            "cid",
        )
    )
    pub = result.public()
    assert pub["checked"] == 1 and pub["supported"] == 1
    assert [c["verdict"] for c in pub["claims"]] == ["supported", "uncited"]  # [S9] is not a real source


def _search(handler: httpx.MockTransport, ip: str, allow_private: bool) -> SearxngSearch:
    async def resolver(host: str, port: int) -> list[str]:
        return [ip]

    return SearxngSearch("http://search.local", httpx.AsyncClient(transport=handler), resolver, allow_private)


def test_web_results_are_filtered_and_bounded() -> None:
    results = [{"title": f"t{i}", "url": f"https://e.com/{i}", "content": "x" * 2000} for i in range(9)]
    results.insert(0, {"title": "bad", "url": "ftp://e.com", "content": "x"})
    client = _search(
        httpx.MockTransport(lambda r: httpx.Response(200, json={"results": results})), "93.184.216.34", False
    )
    out = asyncio.run(client.search("q"))
    assert len(out) == 5 and all(r.url.startswith("https://") for r in out) and len(out[0].snippet) == 800


def test_web_search_refuses_private_addresses_unless_allowed() -> None:
    handler = httpx.MockTransport(lambda r: httpx.Response(200, json={"results": []}))
    with pytest.raises(WebSearchError):
        asyncio.run(_search(handler, "10.0.0.5", False).search("q"))
    assert asyncio.run(_search(handler, "10.0.0.5", True).search("q")) == []
    with pytest.raises(WebSearchError):
        asyncio.run(
            _search(handler, "169.254.169.254", True).search("q")
        )  # metadata endpoint: always blocked


def test_web_search_errors_are_contained() -> None:
    client = _search(httpx.MockTransport(lambda r: httpx.Response(502)), "93.184.216.34", False)
    with pytest.raises(WebSearchError):
        asyncio.run(client.search("q"))
