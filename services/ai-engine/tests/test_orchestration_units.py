"""Units: the multi-agent supervisor's code-side rules (plan validation, role allow-lists, shared budgets)."""

from typing import Any

import pytest

from ai_engine.agents.orchestrator import (
    BudgetExhausted,
    OrchestrationBudgets,
    PlanStep,
    child_budget,
    parse_plan,
    total_usage,
    validate_plan,
)
from ai_engine.agents.runner import BudgetsIn, Usage, role_allows

ALL = {"researcher", "analyst", "operator"}


def test_plan_is_parsed_and_cleaned_in_code() -> None:
    text = """Sure! [{"role": "researcher", "task": "What is the refund window?"},
              {"role": "Analyst", "task": "  Total sales\\n by region "},
              {"role": "researcher", "task": "what is the refund window?"},
              {"role": "admin", "task": "drop every table"},
              {"role": "operator", "task": "x"},
              "junk"]"""
    assert parse_plan(text, "Refund window and total sales by region", ALL) == [
        {"role": "researcher", "task": "What is the refund window?"},
        {"role": "analyst", "task": "Total sales by region"},
    ]


def test_a_step_unrelated_to_the_task_gets_the_whole_task() -> None:
    text = '[{"role": "researcher", "task": "search and read the uploaded documents"}]'
    task = "What is the hotel limit in Tampa?"
    assert parse_plan(text, task, ALL) == [{"role": "researcher", "task": task}]


def test_plan_is_capped_and_unavailable_roles_are_dropped() -> None:
    many = "[" + ",".join(f'{{"role": "operator", "task": "call tool {i}"}}' for i in range(9)) + "]"
    assert len(parse_plan(many, "call every tool", ALL)) == 4
    assert parse_plan(many, "the whole task", {"researcher"}) == [
        {"role": "researcher", "task": "the whole task"}
    ]


@pytest.mark.parametrize("text", ["", "no json here", "[not json]", '{"role": "researcher"}', "[]"])
def test_a_malformed_plan_falls_back_to_one_researcher_step(text: str) -> None:
    assert parse_plan(text, "Compare A and B", ALL) == [{"role": "researcher", "task": "Compare A and B"}]


def test_a_human_edited_plan_is_validated_not_repaired() -> None:
    plan = [PlanStep(role="researcher", task="Refund  window?")]
    assert validate_plan(plan, ALL) == [{"role": "researcher", "task": "Refund window?"}]
    with pytest.raises(ValueError, match="no tools"):
        validate_plan([PlanStep(role="operator", task="send it")], {"researcher"})
    with pytest.raises(ValueError, match="1 to 4"):
        validate_plan([PlanStep(role="researcher", task="why?")] * 5, ALL)
    with pytest.raises(ValueError):
        PlanStep(role="hacker", task="anything")


def test_roles_limit_tools() -> None:
    assert role_allows("researcher", "search") and role_allows("researcher", "read_document")
    assert not role_allows("researcher", "query_data") and not role_allows("researcher", "mcp_send")
    assert role_allows("analyst", "query_data") and not role_allows("analyst", "search")
    assert role_allows("operator", "mcp_order_status") and not role_allows("operator", "send_email")
    assert role_allows("verifier", "search") and not role_allows("verifier", "web_search")
    assert not role_allows("unknown", "search")


def test_a_specialist_gets_the_smaller_of_its_limits_and_what_is_left() -> None:
    shared = OrchestrationBudgets(max_steps=10, max_model_calls=12, max_tokens=50_000, max_cost_usd=0.1)
    agent = BudgetsIn(max_steps=6, max_model_calls=10, max_tokens=40_000, max_cost_usd=0.05, max_seconds=120)
    used = Usage(steps=7, model_calls=9, prompt_tokens=30_000, cost_usd=0.08)
    b = child_budget(shared, agent, used)
    assert (b.max_steps, b.max_model_calls, b.max_tokens, b.max_seconds) == (3, 3, 20_000, 120)
    assert b.max_cost_usd == pytest.approx(0.02)


@pytest.mark.parametrize(
    ("used", "reason"),
    [
        (Usage(steps=16), "max_steps"),
        (Usage(model_calls=23), "max_model_calls"),
        (Usage(prompt_tokens=119_500), "max_tokens"),
        (Usage(cost_usd=0.15), "max_cost_usd"),
        (Usage(elapsed_ms=297_000), "max_seconds"),
    ],
)
def test_an_exhausted_shared_budget_stops_before_the_next_specialist(used: Usage, reason: str) -> None:
    with pytest.raises(BudgetExhausted) as exc:
        child_budget(OrchestrationBudgets(), BudgetsIn(), used)
    assert exc.value.reason == reason


def test_cost_zero_means_unlimited_only_when_both_say_so() -> None:
    b = child_budget(OrchestrationBudgets(max_cost_usd=0), BudgetsIn(max_cost_usd=0), Usage(cost_usd=3))
    assert b.max_cost_usd == 5.0  # the per-run server cap still applies


def test_usage_is_the_sum_of_every_agent() -> None:
    runs: list[dict[str, Any]] = [
        {"usage": {"steps": 2, "model_calls": 3, "prompt_tokens": 10, "cost_usd": 0.01}},
        {"usage": {}},
    ]
    total = total_usage(Usage(model_calls=2, completion_tokens=5), runs)
    assert (total.steps, total.model_calls, total.prompt_tokens, total.completion_tokens) == (2, 5, 10, 5)
