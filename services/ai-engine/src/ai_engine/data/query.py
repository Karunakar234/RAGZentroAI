"""Question → SQL → sandboxed result, shared by chat, the agent tool and the API."""

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from ai_engine.data.engine import QueryRefused, QueryResult, render_result, run_query
from ai_engine.data.sqlgen import write_sql
from ai_engine.data.store import DataStore
from ai_engine.llm.service import ModelService


@dataclass
class DataAnswer:
    """What one data step did (always recorded in the trace, also when nothing came back)."""

    used: bool
    sql: str | None = None
    result: QueryResult | None = None
    error: dict[str, str] | None = None
    tables: list[str] = field(default_factory=list)
    ms: int = 0

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "used": self.used,
            "sql": self.sql,
            "error": self.error,
            "tables": self.tables,
            "ms": self.ms,
        }
        if self.result is not None:
            out |= {
                "columns": self.result.columns,
                "rows": self.result.rows[:50],
                "row_count": len(self.result.rows),
                "truncated": self.result.truncated,
                "elapsed_ms": self.result.elapsed_ms,
            }
        return out

    def rendered(self) -> str:
        assert self.result is not None
        return render_result(self.result)


async def execute(
    store: DataStore, org: UUID, kb_ids: list[UUID], sql: str, max_rows: int = 200
) -> QueryResult:
    tables = await store.queryable(org, kb_ids)
    if not tables:
        raise QueryRefused("no_tables", "There are no queryable tables in this knowledge base.")
    # SQLite is synchronous: run it off the event loop (the sandbox's own deadline stops long queries)
    return await asyncio.to_thread(run_query, tables, sql, max_rows=max_rows)


async def ask(
    store: DataStore, models: ModelService, org: UUID, kb_ids: list[UUID], question: str, model: str, cid: str
) -> DataAnswer:
    started = time.perf_counter()
    tables = await store.queryable(org, kb_ids)
    names = [t.sql_name for t in tables]
    if not tables:
        return DataAnswer(used=False, tables=names)
    sql = await write_sql(models, org, model, question, tables, cid)
    if sql is None:
        return DataAnswer(used=False, tables=names, ms=int((time.perf_counter() - started) * 1000))
    try:
        result = await asyncio.to_thread(run_query, tables, sql)
    except QueryRefused as exc:
        return DataAnswer(
            used=False,
            sql=sql,
            error={"code": exc.code, "message": exc.message},
            tables=names,
            ms=int((time.perf_counter() - started) * 1000),
        )
    return DataAnswer(
        used=True, sql=sql, result=result, tables=names, ms=int((time.perf_counter() - started) * 1000)
    )
