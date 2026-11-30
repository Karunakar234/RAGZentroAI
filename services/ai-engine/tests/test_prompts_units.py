"""Units: prompt templates are plain text with {{variables}}: no code, no re-expansion, strict limits."""

import pytest

from ai_engine.prompts.render import TemplateError, check, render, variables


def test_variables_are_found_in_order_once() -> None:
    assert variables("Compare {{a}} with {{ b }} and {{a}} again") == ["a", "b"]
    assert check("No variables at all.") == []


def test_render_fills_every_variable_once_and_never_re_expands() -> None:
    text = render(
        "Summarize {{topic}} for {{audience}}.", {"topic": "{{audience}} secrets", "audience": "ops"}
    )
    assert text == "Summarize {{audience}} secrets for ops."


@pytest.mark.parametrize(
    ("template", "values", "message"),
    [
        ("Hi {{name}}", {}, "missing values for: name"),
        ("Hi {{name}}", {"name": "   "}, "missing values for: name"),
        ("Hi {{name}}", {"name": "x", "other": "y"}, "unknown variables: other"),
        ("Hi {{name}}", {"name": "x" * 2001}, "longer than 2000"),
        ("Hi {{ name ", {}, "unbalanced"),
        ("Hi {{1abc}}", {}, "unbalanced"),
        ("Hi {{a.b}}", {}, "unbalanced"),
        ("Hi {{__import__('os')}}", {}, "unbalanced"),
        ("   ", {}, "empty"),
        ("x" * 8001, {}, "at most 8000"),
        (" ".join(f"{{{{v{i}}}}}" for i in range(21)), {}, "at most 20 variables"),
    ],
)
def test_bad_templates_and_values_are_refused_with_safe_messages(
    template: str, values: dict[str, str], message: str
) -> None:
    with pytest.raises(TemplateError, match=message.replace("(", r"\(")):
        render(template, values)


def test_the_rendered_text_is_capped() -> None:
    with pytest.raises(TemplateError, match="rendered prompt"):
        render("{{a}}{{b}}{{c}}{{d}}{{e}}", {k: "x" * 2000 for k in "abcde"})
