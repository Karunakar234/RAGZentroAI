"""Internal structured-data API (called by the api-gateway): data sources (uploads and read-only PostgreSQL
snapshots), table allow-lists, previews and sandboxed queries.

Connection strings are encrypted at rest and never returned: responses carry only a `user@host:port/db` hint.
Errors are our own fixed messages; driver errors are never echoed (they can contain host names or SQL).
"""

import logging
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from ai_engine.data import external
from ai_engine.data.engine import QueryRefused
from ai_engine.data.parse import MAX_BYTES, DataFileError, parse_data_file
from ai_engine.data.query import ask, execute
from ai_engine.data.schema import type_table
from ai_engine.data.store import DataStore, DuplicateSource
from ai_engine.ingestion.api import clean_filename, jsonable
from ai_engine.ingestion.store import IngestionStore
from ai_engine.llm.api import Org, problem
from ai_engine.llm.secrets import SecretBox, SecretsUnavailable
from ai_engine.llm.service import ModelService
from ai_engine.llm.types import split_model_id
from ai_engine.llm.url_guard import Resolver
from ai_engine.observability import correlation_id_var

log = logging.getLogger(__name__)
PURPOSE = "data-source"


@dataclass
class DataContext:
    store: DataStore
    ingestion: IngestionStore
    models: ModelService
    box: SecretBox
    platform_dsn: str
    allow_private: bool
    resolver: Resolver


def dctx(request: Request) -> DataContext:
    context: DataContext | None = getattr(request.app.state, "data", None)
    if context is None:
        raise HTTPException(503, "Structured data is not available (no database configured).")
    return context


Dctx = Annotated[DataContext, Depends(dctx)]
NAME = Field(min_length=1, max_length=200)


class PickIn(BaseModel):
    schema_name: str = Field(alias="schema", min_length=1, max_length=63)
    table: str = Field(min_length=1, max_length=63)
    columns: list[Annotated[str, Field(min_length=1, max_length=63)]] = Field(
        default_factory=list, max_length=100
    )


class ConnectionIn(BaseModel):
    connection: str = Field(min_length=10, max_length=2000)


class PostgresIn(ConnectionIn):
    name: str = NAME
    tables: list[PickIn] = Field(min_length=1, max_length=50)


class TableUpdateIn(BaseModel):
    enabled: bool | None = None
    columns: dict[Annotated[str, Field(max_length=63)], bool] | None = Field(default=None, max_length=100)


class QueryIn(BaseModel):
    sql: str | None = Field(default=None, min_length=6, max_length=5000)
    question: str | None = Field(default=None, min_length=2, max_length=2000)
    model: str | None = Field(default=None, min_length=3, max_length=200)
    max_rows: int = Field(default=200, ge=1, le=1000)

    @field_validator("model")
    @classmethod
    def _qualified(cls, v: str | None) -> str | None:
        if v is not None:
            split_model_id(v)
        return v


def _source(s: dict[str, Any]) -> dict[str, Any]:
    out = jsonable({k: v for k, v in s.items() if k != "tables"})
    out["tables"] = [jsonable(t) for t in s.get("tables", [])]
    return out


def _refused(exc: external.ConnectionRefused) -> Response:
    status = {"invalid_connection": 400, "forbidden_host": 400, "unknown_table": 400}.get(exc.code, 502)
    return problem(status, "Database refused", exc.message, exc.code)


def build_data_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["data"])

    async def target(c: DataContext, dsn: str) -> tuple[external.Target, str]:
        t = external.parse_target(dsn)
        addresses = await external.check_target(t, c.platform_dsn, c.allow_private, c.resolver)
        return t, addresses[0]

    @router.get("/knowledge-bases/{kb_id}/data-sources", response_model=None)
    async def list_sources(kb_id: UUID, org: Org, c: Dctx) -> Response:
        if await c.ingestion.get_kb(org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        return JSONResponse({"data": [_source(s) for s in await c.store.list_sources(org, kb_id)]})

    @router.post("/knowledge-bases/{kb_id}/data-sources/upload", status_code=201, response_model=None)
    async def upload(
        kb_id: UUID,
        request: Request,
        org: Org,
        c: Dctx,
        filename: Annotated[str, Query(min_length=1, max_length=1000)],
        name: Annotated[str | None, Query(max_length=200)] = None,
    ) -> Response:
        try:
            display = clean_filename(filename)
        except ValueError:
            return problem(
                400, "Invalid file name", "The file name is empty or too long.", "invalid_filename"
            )
        if await c.ingestion.get_kb(org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        body = bytearray()
        async for part in request.stream():
            body += part
            if len(body) > MAX_BYTES:
                return problem(413, "File too large", "Data files may be at most 20 MB.", "too_large")
        try:
            parsed = parse_data_file(bytes(body), display)
        except DataFileError as exc:
            return problem(
                415 if exc.code == "unsupported_type" else 400, "File rejected", exc.message, exc.code
            )
        used = await c.store.table_names(org, kb_id)
        multi = len(parsed) > 1
        tables = [
            type_table(p.name if multi else PurePosixPath(display).stem, p.headers, p.rows, used)
            for p in parsed
        ]
        try:
            source = await c.store.create_source(
                org, kb_id, (name or display).strip()[:200] or display, "upload", tables=tables
            )
        except DuplicateSource:
            return problem(409, "Name taken", "A data source with this name already exists.", "duplicate")
        sources = await c.store.list_sources(org, kb_id)
        return JSONResponse(_source(next(s for s in sources if s["id"] == source["id"])), status_code=201)

    @router.post("/knowledge-bases/{kb_id}/data-sources/postgres/discover", response_model=None)
    async def discover(kb_id: UUID, body: ConnectionIn, org: Org, c: Dctx) -> Response:
        if await c.ingestion.get_kb(org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        try:
            t, address = await target(c, body.connection)
            tables = await external.with_timeout(external.discover(body.connection, address), 30)
        except external.ConnectionRefused as exc:
            return _refused(exc)
        return JSONResponse({"connection_hint": t.hint(), "tables": tables})

    @router.post("/knowledge-bases/{kb_id}/data-sources/postgres", status_code=201, response_model=None)
    async def connect(kb_id: UUID, body: PostgresIn, org: Org, c: Dctx) -> Response:
        if await c.ingestion.get_kb(org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        try:
            t, address = await target(c, body.connection)
            tables = await external.with_timeout(
                external.import_tables(
                    body.connection,
                    address,
                    [{"schema": p.schema_name, "table": p.table, "columns": p.columns} for p in body.tables],
                    await c.store.table_names(org, kb_id),
                )
            )
        except external.ConnectionRefused as exc:
            return _refused(exc)
        try:
            source_id = uuid4()
            secret = c.box.encrypt(body.connection, org, str(source_id), PURPOSE)
        except SecretsUnavailable:
            return problem(
                503,
                "Secrets unavailable",
                "Set RAGZ_SECRETS_KEY to store connections.",
                "secrets_unavailable",
            )
        try:
            source = await c.store.create_source(
                org,
                kb_id,
                body.name.strip(),
                "postgres",
                source_id=source_id,
                ciphertext=secret.ciphertext,
                nonce=secret.nonce,
                hint=t.hint(),
                tables=tables,
            )
        except DuplicateSource:
            return problem(409, "Name taken", "A data source with this name already exists.", "duplicate")
        sources = await c.store.list_sources(org, kb_id)
        return JSONResponse(_source(next(s for s in sources if s["id"] == source["id"])), status_code=201)

    @router.post("/data-sources/{source_id}/sync", response_model=None)
    async def sync(source_id: UUID, org: Org, c: Dctx) -> Response:
        """Re-import the same tables and columns from the stored (encrypted) connection."""
        source = await c.store.get_source(org, source_id)
        secret = await c.store.connection(org, source_id)
        if source is None or secret is None:
            return problem(404, "Not found", "No such PostgreSQL data source.", "not_found")
        try:
            dsn = c.box.decrypt(secret[0], secret[1], org, str(source_id), PURPOSE)
        except SecretsUnavailable:
            return problem(
                503, "Secrets unavailable", "The connection cannot be decrypted.", "secrets_unavailable"
            )
        current = next(
            s for s in await c.store.list_sources(org, source["knowledge_base_id"]) if s["id"] == source_id
        )
        picks = []
        for tbl in current["tables"]:
            schema, _, table = str(tbl["original_name"]).partition(".")
            picks.append(
                {"schema": schema, "table": table, "columns": [col["original"] for col in tbl["columns"]]}
            )
        try:
            _, address = await target(c, dsn)
            tables = await external.with_timeout(
                external.import_tables(
                    dsn,
                    address,
                    picks,
                    await c.store.table_names(org, source["knowledge_base_id"], exclude_source=source_id),
                )
            )
        except external.ConnectionRefused as exc:
            await c.store.mark_failed(org, source_id, exc.code, exc.message)
            return _refused(exc)
        # keep the allow-list decisions across a sync
        old = {t["original_name"]: t for t in current["tables"]}
        for t in tables:
            prev = old.get(t.original_name)
            if prev:
                allowed = {col["original"]: col.get("allowed", True) for col in prev["columns"]}
                for col in t.columns:
                    col["allowed"] = allowed.get(col["original"], True)
        await c.store.replace_tables(org, source_id, tables)
        disabled = {t["original_name"] for t in current["tables"] if not t["enabled"]}
        for s in await c.store.list_sources(org, source["knowledge_base_id"]):
            for nt in s["tables"] if s["id"] == source_id else []:
                if nt["original_name"] in disabled:
                    await c.store.update_table(org, nt["id"], False, None)
        updated = next(
            s for s in await c.store.list_sources(org, source["knowledge_base_id"]) if s["id"] == source_id
        )
        return JSONResponse(_source(updated))

    @router.delete("/data-sources/{source_id}", status_code=204, response_model=None)
    async def delete(source_id: UUID, org: Org, c: Dctx) -> Response:
        if not await c.store.delete_source(org, source_id):
            return problem(404, "Not found", "No such data source.", "not_found")
        return Response(status_code=204)

    @router.patch("/data-tables/{table_id}", response_model=None)
    async def update_table(table_id: UUID, body: TableUpdateIn, org: Org, c: Dctx) -> Response:
        table = await c.store.update_table(org, table_id, body.enabled, body.columns)
        if table is None:
            return problem(404, "Not found", "No such table.", "not_found")
        return JSONResponse(jsonable(table))

    @router.get("/data-tables/{table_id}/rows", response_model=None)
    async def rows(
        table_id: UUID, org: Org, c: Dctx, limit: Annotated[int, Query(ge=1, le=200)] = 50
    ) -> Response:
        table = await c.store.preview(org, table_id, limit)
        if table is None:
            return problem(404, "Not found", "No such table.", "not_found")
        return JSONResponse(jsonable(table))

    @router.post("/knowledge-bases/{kb_id}/data-query", response_model=None)
    async def query(kb_id: UUID, body: QueryIn, org: Org, c: Dctx) -> Response:
        """Run SQL (or a question turned into SQL by a model) in the sandbox, over allow-listed data only."""
        if (body.sql is None) == (body.question is None):
            return problem(400, "Invalid request", "Give either sql or question.", "invalid_request")
        if await c.ingestion.get_kb(org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        if body.question is not None:
            if body.model is None:
                return problem(400, "Invalid request", "A question needs a model.", "invalid_request")
            answer = await ask(
                c.store, c.models, org, [kb_id], body.question, body.model, correlation_id_var.get()
            )
            return JSONResponse(answer.public())
        assert body.sql is not None
        try:
            result = await execute(c.store, org, [kb_id], body.sql, body.max_rows)
        except QueryRefused as exc:
            return problem(400, "Query refused", exc.message, exc.code)
        return JSONResponse(
            {
                "sql": result.sql,
                "columns": result.columns,
                "rows": result.rows,
                "row_count": len(result.rows),
                "truncated": result.truncated,
                "elapsed_ms": result.elapsed_ms,
                "tables": result.tables,
            }
        )

    return router
