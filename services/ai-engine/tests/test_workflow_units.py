"""Units (v0.16): the workflow expression sandbox, cron schedules and graph validation."""

from datetime import UTC, datetime

import pytest

from ai_engine.workflows.cron import Cron, CronError
from ai_engine.workflows.expr import ExprError, evaluate, references, render
from ai_engine.workflows.graph import diff, validate

SCOPE = {
    "input": {"q": "Refunds?", "n": 3, "tags": ["a", "b"]},
    "nodes": {"ans": {"text": "Thirty days", "citations": [1]}},
}


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ("input.q", "Refunds?"),
        ('input["n"] * 2 + 1', 7),
        ("len(nodes.ans.citations) > 0 and contains(nodes.ans.text, 'thirty')", True),
        ("upper(input.tags[1])", "B"),
        ("'yes' if input.n >= 3 else 'no'", "yes"),
        ("default(input.missing, 'fallback')", "fallback"),
        ("input.tags[5]", None),
        ("join(input.tags, '+')", "a+b"),
        ("not (input.n in [1, 2])", True),
        ("input.n / 0", None),  # NaN check below
        ("{'a': input.n, 'b': [1, 2]}", {"a": 3, "b": [1, 2]}),
        ("1 < input.n < 5", True),
        ("'n=' + input.n", "n=3"),
    ],
)
def test_expressions_evaluate(expr: str, value: object) -> None:
    got = evaluate(expr, SCOPE)
    if expr.endswith("/ 0"):
        assert got != got  # NaN, never an exception
    else:
        assert got == value


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os').system('id')",
        "input.__class__",
        "().__class__.__bases__",
        "open('/etc/passwd')",
        "[x for x in input.tags]",
        "lambda: 1",
        "2 ** 1000000",
        "eval('1')",
        "input.q.upper()",
        "len(x=1)",
        "secret",
        "a = 1",
        "x" * 1001,
        "",
    ],
)
def test_unsafe_or_invalid_expressions_are_refused(expr: str) -> None:
    with pytest.raises(ExprError):
        evaluate(expr, SCOPE)


def test_size_limits_stop_memory_blowups() -> None:
    with pytest.raises(ExprError):
        evaluate("input.q * 10", SCOPE)  # strings cannot be multiplied
    big = {"input": {"s": "x" * 60_000}, "nodes": {}}
    with pytest.raises(ExprError, match="longer than"):
        evaluate("input.s + input.s", big)


def test_templates_render_once_and_report_references() -> None:
    assert render("Q: {{ input.q }} ({{input.n}})", SCOPE) == "Q: Refunds? (3)"
    assert render("{{ input.q }}", {"input": {"q": "{{ input.q }}"}, "nodes": {}}) == "{{ input.q }}"
    assert references("nodes.ans.text + nodes['other'].x") == {"ans", "other"}


@pytest.mark.parametrize(
    ("cron", "after", "expected"),
    [
        ("0 9 * * 1-5", "2026-11-28T12:00:00", "2026-11-30T09:00:00"),  # Saturday -> Monday 09:00
        ("*/15 * * * *", "2026-11-30T10:07:30", "2026-11-30T10:15:00"),
        ("30 2 1 * *", "2026-11-30T03:00:00", "2026-12-01T02:30:00"),
        ("0 0 29 2 *", "2026-03-01T00:00:00", "2028-02-29T00:00:00"),
        ("5 4 * * 0", "2026-11-30T00:00:00", "2026-12-06T04:05:00"),  # Sunday as 0
        ("5 4 * * 7", "2026-11-30T00:00:00", "2026-12-06T04:05:00"),  # and as 7
    ],
)
def test_cron_next_fire(cron: str, after: str, expected: str) -> None:
    got = Cron(cron).next_after(datetime.fromisoformat(after).replace(tzinfo=UTC))
    assert got == datetime.fromisoformat(expected).replace(tzinfo=UTC)


@pytest.mark.parametrize(
    "cron",
    [
        "* * * * *",
        "*/2 * * * *",
        "0,3 * * * *",
        "61 * * * *",
        "* * *",
        "a b c d e",
        "0 24 * * *",
        "*/0 * * * *",
    ],
)
def test_cron_refuses_invalid_or_too_frequent(cron: str) -> None:
    with pytest.raises(CronError):
        Cron(cron)


def node(i: str, t: str, **config: object) -> dict:
    return {"id": i, "type": t, "config": config}


KB = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f"
GOOD = {
    "nodes": [
        node("start", "trigger"),
        node("ans", "answer", knowledge_base_id=KB, question="{{ input.q }}", model="ollama/qwen3:0.6b"),
        node("check", "condition", expression="len(nodes.ans.citations) > 0"),
        node("ok", "output", value="nodes.ans.text"),
        node("fallback", "output", value="'No answer'"),
    ],
    "edges": [
        {"source": "start", "target": "ans"},
        {"source": "ans", "target": "check"},
        {"source": "check", "target": "ok", "handle": "true"},
        {"source": "check", "target": "fallback", "handle": "false"},
    ],
}


def test_a_valid_graph_has_no_problems() -> None:
    graph, problems = validate(GOOD)
    assert graph is not None and problems == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda g: g["edges"].append({"source": "ok", "target": "ans"}), "cycle"),
        (lambda g: g["nodes"].append(node("start2", "trigger")), "exactly one trigger"),
        (lambda g: g["edges"].pop(), "both a true and a false"),
        (lambda g: g["edges"].append({"source": "ans", "target": "ok", "handle": "true"}), "not an output"),
        (lambda g: g["nodes"][1]["config"].update(question="{{ nodes.ok.text }}"), "does not run before"),
        (
            lambda g: g["nodes"][2]["config"].update(expression="__import__('os')"),
            "only the built-in functions",
        ),
        (lambda g: g["nodes"][1]["config"].pop("model"), "model"),
        (lambda g: g["nodes"].append(node("lonely", "transform", expression="1")), "not connected"),
        (lambda g: g["edges"].append({"source": "ans", "target": "start"}), "trigger cannot"),
        (lambda g: g["nodes"].append(node("bad id!", "output", value="1")), "pattern"),
        (lambda g: g["nodes"][1].update(type="shell"), "type"),
    ],
)
def test_invalid_graphs_are_reported(change, message: str) -> None:  # type: ignore[no-untyped-def]
    import copy

    g = copy.deepcopy(GOOD)
    change(g)
    _, problems = validate(g)
    assert any(message in p.message for p in problems), problems


def test_diff_ignores_positions() -> None:
    import copy

    new = copy.deepcopy(GOOD)
    new["nodes"][0]["position"] = {"x": 100, "y": 5}
    new["nodes"][3]["config"]["value"] = "upper(nodes.ans.text)"
    new["nodes"].append(node("extra", "output", value="1"))
    new["edges"].append({"source": "check", "target": "extra", "handle": "true"})
    d = diff(GOOD, new)
    assert (
        d["nodes_added"] == ["extra"]
        and d["nodes_changed"] == ["ok"]
        and d["edges_added"] == [["check", "extra", "true"]]
    )
