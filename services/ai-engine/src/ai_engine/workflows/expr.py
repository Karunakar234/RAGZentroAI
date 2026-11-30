"""A small, safe expression language for workflow nodes (v0.16).

Expressions look like Python but are parsed with `ast` and evaluated by this module's own interpreter. Only
literals, names (`input`, `nodes`, `item`), field access (`nodes.answer.text`, `x["key"]`, `x[0]`),
arithmetic, comparisons, boolean logic, conditional expressions and a fixed list of functions are allowed.
There is no `eval`, no attribute access on Python objects (only dict keys and list indexes), no imports, no
lambdas, no comprehensions and no `**`, and both the expression and its results are size-limited.

Text fields use `{{ expression }}` placeholders; everything outside the braces is literal text.
"""

import ast
import json
import math
import re
from collections.abc import Callable
from typing import Any

MAX_EXPRESSION = 1000
MAX_NODES = 200
MAX_TEXT = 100_000
MAX_LIST = 10_000
PLACEHOLDER = re.compile(r"\{\{(.*?)\}\}", re.S)


class ExprError(ValueError):
    """A fixed, client-safe message about an invalid or failing expression."""


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return str(v)
    return json.dumps(v, ensure_ascii=False, default=str)


def _cap(v: Any) -> Any:
    if isinstance(v, str) and len(v) > MAX_TEXT:
        raise ExprError(f"a text value is longer than {MAX_TEXT} characters")
    if isinstance(v, list) and len(v) > MAX_LIST:
        raise ExprError(f"a list is longer than {MAX_LIST} items")
    return v


def _num(v: Any) -> float | int:
    if isinstance(v, bool) or not isinstance(v, int | float):
        raise ExprError("expected a number")
    return v


FUNCTIONS: dict[str, Any] = {
    "len": lambda x: len(x) if isinstance(x, str | list | dict) else 0,
    "lower": lambda x: _text(x).lower(),
    "upper": lambda x: _text(x).upper(),
    "strip": lambda x: _text(x).strip(),
    "str": _text,
    "int": lambda x: int(float(x)) if isinstance(x, str | int | float) and not isinstance(x, bool) else 0,
    "float": lambda x: float(x) if isinstance(x, str | int | float) and not isinstance(x, bool) else 0.0,
    "round": lambda x, n=0: round(_num(x), int(_num(n))),
    "min": lambda *a: min(a[0] if len(a) == 1 else a),
    "max": lambda *a: max(a[0] if len(a) == 1 else a),
    "contains": lambda h, n: (
        (n in h) if isinstance(h, list | dict) else (_text(n).lower() in _text(h).lower())
    ),
    "startswith": lambda h, n: _text(h).startswith(_text(n)),
    "join": lambda xs, sep=", ": _text(sep).join(_text(x) for x in (xs if isinstance(xs, list) else [xs])),
    "split": lambda s, sep=None: _text(s).split(sep if sep is None else _text(sep))[:MAX_LIST],
    "replace": lambda s, a, b: _text(s).replace(_text(a), _text(b)),
    "default": lambda x, d: d if x is None or x == "" or x == [] else x,
    "first": lambda xs: xs[0] if isinstance(xs, list) and xs else None,
    "keys": lambda d: list(d.keys()) if isinstance(d, dict) else [],
    "json": lambda x: json.dumps(x, ensure_ascii=False, default=str),
    "abs": lambda x: abs(_num(x)),
}

_BIN: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: lambda a, b: a + b if not (isinstance(a, str) or isinstance(b, str)) else _text(a) + _text(b),
    ast.Sub: lambda a, b: _num(a) - _num(b),
    ast.Mult: lambda a, b: _num(a) * _num(b),
    ast.Div: lambda a, b: _num(a) / _num(b) if _num(b) != 0 else math.nan,
    ast.FloorDiv: lambda a, b: _num(a) // _num(b) if _num(b) != 0 else math.nan,
    ast.Mod: lambda a, b: _num(a) % _num(b) if _num(b) != 0 else math.nan,
}
_CMP: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: lambda a, b: a == b,
    ast.NotEq: lambda a, b: a != b,
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
    ast.In: lambda a, b: a in b if isinstance(b, list | dict | str) else False,
    ast.NotIn: lambda a, b: a not in b if isinstance(b, list | dict | str) else True,
}
NAMES = ("input", "nodes", "item")


def parse(source: str) -> ast.Expression:
    """Parse and check an expression once (at save time and before every run)."""
    if not isinstance(source, str) or not source.strip():
        raise ExprError("the expression is empty")
    if len(source) > MAX_EXPRESSION:
        raise ExprError(f"an expression has at most {MAX_EXPRESSION} characters")
    try:
        tree = ast.parse(source.strip(), mode="eval")
    except SyntaxError as exc:
        raise ExprError("the expression is not valid") from exc
    for count, node in enumerate(ast.walk(tree), start=1):
        if count > MAX_NODES:
            raise ExprError("the expression is too complex")
        allowed = (
            ast.Expression,
            ast.Constant,
            ast.Name,
            ast.Load,
            ast.Attribute,
            ast.Subscript,
            ast.BinOp,
            ast.UnaryOp,
            ast.BoolOp,
            ast.Compare,
            ast.IfExp,
            ast.Call,
            ast.List,
            ast.Dict,
            ast.Tuple,
            ast.And,
            ast.Or,
            ast.Not,
            ast.USub,
            ast.UAdd,
            *_BIN,
            *_CMP,
        )
        if not isinstance(node, allowed):
            raise ExprError(f"'{type(node).__name__}' is not allowed in expressions")
        if (
            isinstance(node, ast.Name)
            and node.id not in (*NAMES, "true", "false", "null")
            and node.id not in FUNCTIONS
        ):
            raise ExprError(f"unknown name '{node.id}'")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ExprError("names starting with _ are not allowed")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
                raise ExprError("only the built-in functions can be called")
            if node.keywords:
                raise ExprError("functions take positional arguments only")
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and len(node.value) > MAX_EXPRESSION
        ):
            raise ExprError("a text constant is too long")
    return tree


def references(source: str) -> set[str]:
    """The node ids an expression reads (`nodes.x` or `nodes["x"]`)."""
    out: set[str] = set()
    for node in ast.walk(parse(source)):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "nodes":
            out.add(node.attr)
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "nodes"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            out.add(node.slice.value)
    return out


def _get(container: Any, key: Any) -> Any:
    if isinstance(container, dict):
        return container.get(key) if isinstance(key, str) else None
    if isinstance(container, list | str) and isinstance(key, int) and not isinstance(key, bool):
        try:
            return container[key]
        except IndexError:
            return None
    return None


def _eval(node: ast.AST, scope: dict[str, Any]) -> Any:
    match node:
        case ast.Expression(body=body):
            return _eval(body, scope)
        case ast.Constant(value=v):
            return v
        case ast.Name(id=name):
            if name in ("true", "false", "null"):
                return {"true": True, "false": False, "null": None}[name]
            return scope.get(name)
        case ast.Attribute(value=v, attr=attr):
            return _get(_eval(v, scope), attr)
        case ast.Subscript(value=v, slice=s):
            return _get(_eval(v, scope), _eval(s, scope))
        case ast.List(elts=elts) | ast.Tuple(elts=elts):
            return _cap([_eval(e, scope) for e in elts])
        case ast.Dict(keys=keys, values=values):
            return {
                _text(_eval(k, scope)): _eval(v, scope)
                for k, v in zip(keys, values, strict=True)
                if k is not None
            }
        case ast.UnaryOp(op=ast.Not(), operand=o):
            return not _eval(o, scope)
        case ast.UnaryOp(op=ast.USub(), operand=o):
            return -_num(_eval(o, scope))
        case ast.UnaryOp(op=ast.UAdd(), operand=o):
            return _num(_eval(o, scope))
        case ast.BoolOp(op=ast.And(), values=vals):
            result: Any = True
            for v in vals:
                result = _eval(v, scope)
                if not result:
                    return result
            return result
        case ast.BoolOp(op=ast.Or(), values=vals):
            result = False
            for v in vals:
                result = _eval(v, scope)
                if result:
                    return result
            return result
        case ast.BinOp(left=left, op=op, right=right):
            return _cap(_BIN[type(op)](_eval(left, scope), _eval(right, scope)))
        case ast.Compare(left=left, ops=ops, comparators=comps):
            a = _eval(left, scope)
            for cop, c in zip(ops, comps, strict=True):
                b = _eval(c, scope)
                try:
                    if not _CMP[type(cop)](a, b):
                        return False
                except TypeError:
                    return False
                a = b
            return True
        case ast.IfExp(test=t, body=b, orelse=e):
            return _eval(b, scope) if _eval(t, scope) else _eval(e, scope)
        case ast.Call(func=ast.Name(id=fn), args=args):
            try:
                return _cap(FUNCTIONS[fn](*[_eval(a, scope) for a in args]))
            except ExprError:
                raise
            except (TypeError, ValueError, OverflowError) as exc:
                raise ExprError(f"{fn}() could not use these values") from exc
    raise ExprError("unsupported expression")


def evaluate(source: str, scope: dict[str, Any]) -> Any:
    return _eval(parse(source), scope)


def template_parts(text: str) -> list[str]:
    """The expressions inside `{{ }}` placeholders."""
    if len(text) > MAX_TEXT:
        raise ExprError("the text is too long")
    return [m.group(1) for m in PLACEHOLDER.finditer(text)]


def render(text: str, scope: dict[str, Any]) -> str:
    """Replace each `{{ expression }}` with its value as text (one pass: results are never re-expanded)."""
    out = PLACEHOLDER.sub(lambda m: _text(evaluate(m.group(1), scope)), text)
    _cap(out)
    return out
