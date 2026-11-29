"""Validate tool arguments against a tool's JSON Schema (the common subset), before anything is sent.

Supported: type (incl. lists), properties, required, additionalProperties, enum, const, string length,
number bounds, array items and length, anyOf / oneOf / allOf. Keywords outside this subset
(`$ref`, `if`/`then`, formats, and `pattern`, whose regular expression could be made to backtrack for a very
long time) are not checked here; the server must validate its own input too. Depth and list sizes are bounded,
so a hostile schema cannot make validation slow.
"""

import re
from typing import Any

MAX_DEPTH = 12
TYPES: dict[str, Any] = {
    "string": str,
    "boolean": bool,
    "object": dict,
    "array": list,
    "null": type(None),
}


def _is_type(value: Any, kind: str) -> bool:
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    expected = TYPES.get(kind)
    return expected is not None and isinstance(value, expected)


def validate(schema: Any, value: Any, path: str = "input", depth: int = 0) -> list[str]:
    if not isinstance(schema, dict) or depth > MAX_DEPTH:
        return []
    errors: list[str] = []
    kind = schema.get("type")
    kinds = (
        [kind]
        if isinstance(kind, str)
        else [k for k in kind if isinstance(k, str)]
        if isinstance(kind, list)
        else []
    )
    if kinds and not any(_is_type(value, k) for k in kinds):
        return [f"{path}: expected {' or '.join(kinds)}"]
    if "enum" in schema and isinstance(schema["enum"], list) and value not in schema["enum"]:
        errors.append(f"{path}: must be one of {schema['enum'][:10]}")
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: must be {schema['const']!r}")
    if isinstance(value, str):
        if isinstance(schema.get("minLength"), int) and len(value) < schema["minLength"]:
            errors.append(f"{path}: at least {schema['minLength']} characters")
        if isinstance(schema.get("maxLength"), int) and len(value) > schema["maxLength"]:
            errors.append(f"{path}: at most {schema['maxLength']} characters")
    if _is_type(value, "number"):
        number = float(value)
        for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
            bound = schema.get(key)
            if not isinstance(bound, (int, float)) or isinstance(bound, bool):
                continue
            b = float(bound)
            ok = {
                "minimum": number >= b,
                "maximum": number <= b,
                "exclusiveMinimum": number > b,
                "exclusiveMaximum": number < b,
            }[key]
            if not ok:
                errors.append(f"{path}: {key} {bound}")
    if isinstance(value, dict):
        raw_props = schema.get("properties")
        props: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
        for name in schema.get("required") or []:
            if isinstance(name, str) and name not in value:
                errors.append(f"{path}.{name}: required")
        extra = schema.get("additionalProperties", True)
        for name, item in value.items():
            if name in props:
                errors += validate(props[name], item, f"{path}.{name}", depth + 1)
            elif extra is False:
                errors.append(f"{path}.{name}: not allowed")
            elif isinstance(extra, dict):
                errors += validate(extra, item, f"{path}.{name}", depth + 1)
    if isinstance(value, list):
        if isinstance(schema.get("minItems"), int) and len(value) < schema["minItems"]:
            errors.append(f"{path}: at least {schema['minItems']} items")
        if isinstance(schema.get("maxItems"), int) and len(value) > schema["maxItems"]:
            errors.append(f"{path}: at most {schema['maxItems']} items")
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(value[:1000]):
                errors += validate(schema["items"], item, f"{path}[{i}]", depth + 1)
    for key in ("anyOf", "oneOf"):
        options = schema.get(key)
        if (
            isinstance(options, list)
            and options
            and not any(not validate(o, value, path, depth + 1) for o in options[:20])
        ):
            errors.append(f"{path}: matches none of the allowed shapes")
    if isinstance(schema.get("allOf"), list):
        for o in schema["allOf"][:20]:
            errors += validate(o, value, path, depth + 1)
    return errors[:20]


def describe_params(schema: dict[str, Any]) -> str:
    """`name: type (required)` list for the agent prompt; names and types only, never free text."""
    raw_props = schema.get("properties")
    props: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
    required = set(schema.get("required") or [])
    parts = []
    for name, sub in list(props.items())[:20]:
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", str(name)):
            continue
        kind = sub.get("type", "any") if isinstance(sub, dict) else "any"
        kind = "|".join(k for k in kind if isinstance(k, str)) if isinstance(kind, list) else str(kind)
        parts.append(f'"{name}": {kind[:20]}' + ("" if name in required else " (optional)"))
    return ", ".join(parts)
