"""Parsed tables into typed, SQL-safe tables: identifier names, inferred column types, converted cells."""

import re
from dataclasses import dataclass
from typing import Any

IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
RESERVED = {
    "select",
    "from",
    "where",
    "group",
    "order",
    "by",
    "limit",
    "table",
    "index",
    "join",
    "on",
    "as",
    "and",
    "or",
    "not",
    "null",
    "values",
    "insert",
    "update",
    "delete",
    "create",
    "drop",
    "union",
    "case",
    "when",
    "then",
    "else",
    "end",
    "having",
    "distinct",
    "all",
    "in",
    "is",
    "like",
    "between",
    "exists",
    "with",
    "default",
}


def identifier(raw: str, used: set[str], prefix: str = "c") -> str:
    """A lower-case SQL identifier unique within `used` (added to it)."""
    base = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")[:50] or prefix
    if not base[0].isalpha():
        base = f"{prefix}_{base}"
    if base in RESERVED or base.startswith("sqlite"):  # sqlite_* names are SQLite's own
        base = f"{prefix}_{base}"
    name, n = base, 2
    while name in used:
        name = f"{base}_{n}"
        n += 1
    used.add(name)
    assert IDENT.match(name)
    return name


def _as_int(v: str) -> int | None:
    t = v.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})+", v) else v
    return int(t) if re.fullmatch(r"-?\d{1,18}", t) else None


def _as_float(v: str) -> float | None:
    t = v.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})*(\.\d+)?", v) else v
    try:
        return float(t) if re.fullmatch(r"-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", t) else None
    except ValueError:
        return None


def infer_type(values: list[str | None]) -> str:
    present = [v for v in values if v is not None]
    if not present:
        return "text"
    if all(_as_int(v) is not None for v in present):
        return "integer"
    if all(_as_float(v) is not None for v in present):
        return "real"
    return "text"


def convert(value: str | None, kind: str) -> Any:
    if value is None:
        return None
    if kind == "integer":
        return _as_int(value)
    if kind == "real":
        return _as_float(value)
    return value


@dataclass
class TypedTable:
    sql_name: str
    original_name: str
    columns: list[dict[str, Any]]  # {"name", "original", "type", "allowed"}
    rows: list[list[Any]]


def type_table(
    original_name: str, headers: list[str], rows: list[list[str | None]], used: set[str]
) -> TypedTable:
    cols: set[str] = set()
    columns: list[dict[str, Any]] = []
    for i, header in enumerate(headers):
        kind = infer_type([r[i] for r in rows])
        columns.append(
            {"name": identifier(header, cols), "original": header[:300], "type": kind, "allowed": True}
        )
    typed = [[convert(r[i], str(c["type"])) for i, c in enumerate(columns)] for r in rows]
    return TypedTable(identifier(original_name, used, "t"), original_name[:300], columns, typed)
