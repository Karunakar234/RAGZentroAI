"""The query sandbox: model-written SQL runs here and nowhere else.

For every query, the allow-listed tables and columns of ONE organization's knowledge base are loaded into a
fresh in-memory SQLite database. Tables and columns that are not allow-listed are never loaded, so they do
not exist for the query (invisible, not just refused). Then, before the query runs:

- an authorizer callback permits only SELECT, reads of the loaded tables/columns and a fixed list of pure
  functions; everything else (PRAGMA, ATTACH, writes, DDL, recursive CTEs, sqlite_master,
  load_extension, randomblob…) is denied;
- the database is read-only (`query_only`) and SQLite limits cap statement length, expression depth,
  string sizes and compound selects;
- a progress handler stops the query after a time budget (joins that explode, heavy aggregates);
- only one statement is accepted, and at most `max_rows` rows and `max_cells_chars` characters come back.

Nothing here touches PostgreSQL or the external database: the platform's own tables are unreachable.
"""

import re
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from ai_engine.data.schema import IDENT

MAX_SQL_CHARS = 5_000
DEFAULT_TIMEOUT = 3.0
DEFAULT_MAX_ROWS = 200
MAX_RESULT_CHARS = 200_000
PROGRESS_STEPS = 10_000

ALLOWED_FUNCTIONS = {
    "count",
    "sum",
    "avg",
    "min",
    "max",
    "total",
    "group_concat",
    "round",
    "abs",
    "lower",
    "upper",
    "length",
    "substr",
    "substring",
    "trim",
    "ltrim",
    "rtrim",
    "replace",
    "instr",
    "coalesce",
    "ifnull",
    "nullif",
    "iif",
    "date",
    "time",
    "datetime",
    "julianday",
    "strftime",
    "printf",
    "format",
    "cast",
    "like",
    "glob",
    "typeof",
    "median",
    "char",
    "hex",
    "unicode",
    "sign",
    "ceil",
    "ceiling",
    "floor",
    "trunc",
    "mod",
    "pow",
    "power",
    "sqrt",
    "exp",
    "ln",
    "log",
    "log10",
    "row_number",
    "rank",
    "dense_rank",
    "ntile",
    "lag",
    "lead",
    "first_value",
    "last_value",
    "percent_rank",
    "cume_dist",
    "concat",
    "concat_ws",
    "quote",
}
_SQL_TYPES = {"integer": "INTEGER", "real": "REAL", "text": "TEXT"}


class QueryRefused(Exception):
    """The query is not allowed or failed; `message` is safe to show to a user or a model."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class LoadedTable:
    sql_name: str
    columns: list[dict[str, Any]]  # allowed columns only: {"name", "type"}
    rows: Iterable[list[Any]]  # values in the same order as `columns`


@dataclass
class QueryResult:
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    elapsed_ms: int
    tables: list[str] = field(default_factory=list)


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", sql)


def clean_sql(sql: str) -> str:
    """Basic shape checks before SQLite sees the text (the authorizer is the real guard)."""
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        raise QueryRefused("empty", "The query is empty.")
    if len(sql) > MAX_SQL_CHARS:
        raise QueryRefused("too_long", f"Queries may be at most {MAX_SQL_CHARS} characters.")
    head = _strip_comments(sql).lstrip().lower()
    if not (head.startswith("select") or head.startswith("with")):
        raise QueryRefused("not_select", "Only a single SELECT query is allowed.")
    return sql


def run_query(
    tables: list[LoadedTable],
    sql: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> QueryResult:
    sql = clean_sql(sql)
    conn = sqlite3.connect(":memory:", isolation_level=None)
    try:
        allowed: dict[str, set[str]] = {}
        for t in tables:
            # names come from our own identifier() and the V11 CHECK; re-checked before interpolation
            if not IDENT.match(t.sql_name) or not all(IDENT.match(str(c["name"])) for c in t.columns):
                raise QueryRefused("invalid", "A table or column name is invalid.")
            cols = ", ".join(f'"{c["name"]}" {_SQL_TYPES.get(c["type"], "TEXT")}' for c in t.columns)
            conn.execute(f'CREATE TABLE "{t.sql_name}" ({cols})')
            marks = ", ".join("?" for _ in t.columns)
            conn.executemany(f'INSERT INTO "{t.sql_name}" VALUES ({marks})', t.rows)  # noqa: S608
            allowed[t.sql_name] = {c["name"] for c in t.columns}
        conn.execute("PRAGMA query_only = ON")
        # an unknown "double-quoted" name must be an error, not silently a string literal
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DDL, False)
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
        conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, MAX_SQL_CHARS + 100)
        conn.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 100)
        conn.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 20)
        conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        conn.setlimit(sqlite3.SQLITE_LIMIT_FUNCTION_ARG, 16)
        used_tables: set[str] = set()

        def authorize(
            action: int, arg1: str | None, arg2: str | None, _db: str | None, _src: str | None
        ) -> int:
            if action == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ:
                table, column = (arg1 or "").lower(), (arg2 or "").lower()
                if table in allowed and (column in allowed[table] or column == ""):
                    used_tables.add(table)
                    return sqlite3.SQLITE_OK
                return sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_FUNCTION:
                return sqlite3.SQLITE_OK if (arg2 or "").lower() in ALLOWED_FUNCTIONS else sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_DENY  # PRAGMA, ATTACH, INSERT, CREATE, RECURSIVE, TRANSACTION, …

        deadline = time.monotonic() + timeout
        conn.set_authorizer(authorize)
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, PROGRESS_STEPS)
        started = time.perf_counter()
        try:
            cur = conn.execute(sql)
            columns = [d[0] for d in cur.description or []]
            rows: list[list[Any]] = []
            chars = 0
            truncated = False
            for row in cur:
                if len(rows) >= max_rows:
                    truncated = True
                    break
                values = [v if not isinstance(v, bytes) else "<binary>" for v in row]
                chars += sum(len(str(v)) for v in values)
                if chars > MAX_RESULT_CHARS:
                    truncated = True
                    break
                rows.append(values)
        except sqlite3.ProgrammingError as exc:
            if "one statement" in str(exc):
                raise QueryRefused("multiple_statements", "Only one statement is allowed.") from exc
            raise QueryRefused("invalid", "The query could not be run.") from exc
        except sqlite3.DatabaseError as exc:
            text = str(exc).lower()
            if "interrupted" in text:
                raise QueryRefused("timeout", f"The query took longer than {timeout:g} s.") from exc
            if "not authorized" in text or "prohibited" in text:
                raise QueryRefused(
                    "not_allowed",
                    "The query uses something that is not allowed (only SELECT "
                    "over the listed tables and columns).",
                ) from exc
            if "no such" in text or "syntax" in text or "ambiguous" in text or "misuse" in text:
                # SQLite's own message names only identifiers the query itself used
                raise QueryRefused("invalid", f"SQL error: {str(exc)[:200]}") from exc
            raise QueryRefused("invalid", "The query could not be run.") from exc
        return QueryResult(
            sql, columns, rows, truncated, int((time.perf_counter() - started) * 1000), sorted(used_tables)
        )
    finally:
        conn.close()


def render_result(result: QueryResult, max_rows: int = 50, max_cell: int = 200) -> str:
    """A result as a Markdown-style table (cells are untrusted data; callers neutralize tags)."""

    def cell(v: Any) -> str:
        text = "NULL" if v is None else str(v)
        return text.replace("|", "/").replace("\n", " ")[:max_cell]

    lines = [
        "| " + " | ".join(cell(c) for c in result.columns) + " |",
        "| " + " | ".join("---" for _ in result.columns) + " |",
    ]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in result.rows[:max_rows]]
    if len(result.rows) == 1 and len(result.columns) <= 8:
        # a single row also as "column = value" lines: small models read these more reliably than a table
        lines += [f"{cell(c)} = {cell(v)}" for c, v in zip(result.columns, result.rows[0], strict=False)]
    shown = min(len(result.rows), max_rows)
    if result.truncated or len(result.rows) > max_rows:
        lines.append(f"(first {shown} rows shown; the result has more)")
    elif not result.rows:
        lines.append("(no rows)")
    return "\n".join(lines)
