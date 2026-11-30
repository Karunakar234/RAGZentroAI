"""Prompt templates (v0.15): `{{variable}}` placeholders, nothing else.

There is no expression language, no loops, no includes and no code: a template is plain text in which each
`{{name}}` is replaced by the caller's value, once (a value that itself contains `{{x}}` stays literal). The
rendered text becomes the USER message of a chat or agent run, never the system prompt, so a template has
exactly the authority of a user typing the same words.
"""

import re

VARIABLE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]{0,39})\s*\}\}")
MAX_TEMPLATE = 8000
MAX_VALUE = 2000
MAX_VARIABLES = 20


class TemplateError(ValueError):
    """A fixed, client-safe message."""


def variables(template: str) -> list[str]:
    """Distinct variable names in order of first use."""
    names = list(dict.fromkeys(m.group(1) for m in VARIABLE.finditer(template)))
    if len(names) > MAX_VARIABLES:
        raise TemplateError(f"a template has at most {MAX_VARIABLES} variables")
    return names


def check(template: str) -> list[str]:
    if not template.strip():
        raise TemplateError("the template is empty")
    if len(template) > MAX_TEMPLATE:
        raise TemplateError(f"a template has at most {MAX_TEMPLATE} characters")
    stripped = VARIABLE.sub("", template)
    if "{{" in stripped or "}}" in stripped:
        raise TemplateError("unbalanced or invalid {{variable}}: names are letters, digits and _, up to 40")
    return variables(template)


def render(template: str, values: dict[str, str]) -> str:
    names = check(template)
    missing = [n for n in names if not str(values.get(n, "")).strip()]
    if missing:
        raise TemplateError("missing values for: " + ", ".join(missing))
    unknown = sorted(set(values) - set(names))
    if unknown:
        raise TemplateError("unknown variables: " + ", ".join(unknown[:5]))
    for n in names:
        if len(str(values[n])) > MAX_VALUE:
            raise TemplateError(f"the value of {n} is longer than {MAX_VALUE} characters")
    text = VARIABLE.sub(lambda m: str(values[m.group(1)]), template)  # one pass: values are never re-expanded
    if len(text) > MAX_TEMPLATE:
        raise TemplateError(f"the rendered prompt is longer than {MAX_TEMPLATE} characters")
    return text.strip()
