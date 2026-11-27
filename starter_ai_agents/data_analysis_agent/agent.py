"""
Data analysis agent: ask questions about a CSV/Excel file in plain English.

Design choice: we do NOT let the model write and execute arbitrary pandas
code (that's a remote-code-execution risk and small models get it wrong).
Instead we expose a handful of SAFE, well-described tools. The model picks
the tool and its arguments; our code does the actual computation.
"""
import json
import os
from typing import Callable

import ollama
import pandas as pd

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
MAX_STEPS = 8
MAX_ROWS_RETURNED = 20


def make_tools(df: pd.DataFrame) -> list[Callable]:
    """Create tool functions bound to this DataFrame (closures)."""

    def _check(*cols: str) -> str | None:
        missing = [c for c in cols if c not in df.columns]
        return f"Error: unknown column(s) {missing}. Available: {list(df.columns)}" if missing else None

    def describe_data() -> str:
        """Get the dataset's columns, types, row count, missing values and basic statistics. Call this first."""
        info = {
            "rows": len(df),
            "columns": {c: str(t) for c, t in df.dtypes.items()},
            "missing_values": {c: int(n) for c, n in df.isna().sum().items() if n},
        }
        return json.dumps(info, indent=1) + "\n\n" + df.describe(include="all").round(2).to_string()

    def show_rows(n: int = 5) -> str:
        """Show the first n rows of the dataset.

        Args:
            n: Number of rows to show (max 20).
        """
        return df.head(min(int(n), MAX_ROWS_RETURNED)).to_string()

    def value_counts(column: str, top: int = 10) -> str:
        """Count how often each value appears in a column.

        Args:
            column: Column name.
            top: How many of the most common values to return.
        """
        if err := _check(column):
            return err
        return df[column].value_counts().head(int(top)).to_string()

    def group_aggregate(group_by: str, column: str, agg: str = "sum") -> str:
        """Group rows by one column and aggregate another (e.g. total sales per region).

        Args:
            group_by: Column to group by.
            column: Numeric column to aggregate.
            agg: One of sum, mean, median, min, max, count.
        """
        if err := _check(group_by, column):
            return err
        if agg not in {"sum", "mean", "median", "min", "max", "count"}:
            return "Error: agg must be sum, mean, median, min, max or count"
        result = df.groupby(group_by)[column].agg(agg).sort_values(ascending=False)
        return result.head(MAX_ROWS_RETURNED).round(2).to_string()

    def filter_rows(column: str, operator: str, value: str) -> str:
        """Return rows where a column matches a condition.

        Args:
            column: Column name.
            operator: One of ==, !=, >, >=, <, <=, contains.
            value: Value to compare against.
        """
        if err := _check(column):
            return err
        col = df[column]
        if operator == "contains":
            mask = col.astype(str).str.contains(str(value), case=False, na=False)
        else:
            v = value
            if pd.api.types.is_numeric_dtype(col):
                try:
                    v = float(value)
                except (TypeError, ValueError):
                    return f"Error: {column} is numeric but '{value}' is not a number"
            ops = {"==": col.eq, "!=": col.ne, ">": col.gt, ">=": col.ge, "<": col.lt, "<=": col.le}
            if operator not in ops:
                return "Error: unsupported operator"
            mask = ops[operator](v)
        matched = df[mask]
        return f"{len(matched)} matching rows. First {MAX_ROWS_RETURNED}:\n" + matched.head(MAX_ROWS_RETURNED).to_string()

    def top_n(column: str, n: int = 5, ascending: bool = False) -> str:
        """Get the rows with the highest (or lowest) values in a column.

        Args:
            column: Numeric column to sort by.
            n: Number of rows.
            ascending: True for lowest values, False for highest.
        """
        if err := _check(column):
            return err
        return df.sort_values(column, ascending=bool(ascending)).head(min(int(n), MAX_ROWS_RETURNED)).to_string()

    def correlation(column_a: str, column_b: str) -> str:
        """Pearson correlation between two numeric columns (-1 to 1).

        Args:
            column_a: First numeric column.
            column_b: Second numeric column.
        """
        if err := _check(column_a, column_b):
            return err
        return f"{df[column_a].corr(df[column_b]):.3f}"

    return [describe_data, show_rows, value_counts, group_aggregate, filter_rows, top_n, correlation]


SYSTEM_PROMPT = """You are a careful data analyst. Answer questions about the user's dataset.
Always use the tools to compute numbers; never guess or do mental math on large data.
Start with describe_data if you don't know the columns yet.
Give a clear, short answer with the key numbers, then one sentence of insight."""


def load_table(path_or_buffer, filename: str) -> pd.DataFrame:
    if filename.lower().endswith((".xlsx", ".xls")):
        return pd.read_excel(path_or_buffer)
    return pd.read_csv(path_or_buffer)


def ask(df: pd.DataFrame, question: str, history: list | None = None,
        on_tool_call: Callable[[str, dict, str], None] | None = None) -> tuple[str, list]:
    """Answer a question. Returns (answer, updated_history) so follow-ups keep context."""
    tools = make_tools(df)
    by_name = {t.__name__: t for t in tools}
    messages = history or [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.append({"role": "user", "content": question})

    for _ in range(MAX_STEPS):
        msg = ollama.chat(model=MODEL, messages=messages, tools=tools, options={"temperature": 0}).message
        messages.append(msg)
        if not msg.tool_calls:
            return msg.content, messages
        for call in msg.tool_calls:
            name, args = call.function.name, call.function.arguments or {}
            try:
                result = by_name[name](**args) if name in by_name else f"Unknown tool {name}"
            except Exception as exc:
                result = f"Error: {exc}"
            if on_tool_call:
                on_tool_call(name, args, result)
            messages.append({"role": "tool", "tool_name": name, "content": result})
    return "I couldn't finish the analysis in time. Try a more specific question.", messages


if __name__ == "__main__":
    here = os.path.dirname(__file__)
    data = load_table(os.path.join(here, "sample_sales.csv"), "sample_sales.csv")
    answer, _ = ask(data, "Which region had the highest total revenue?",
                    on_tool_call=lambda n, a, r: print(f"🔧 {n}({a})"))
    print(answer)
