"""Internal connector API (called by the api-gateway). Credentials are write-only."""

from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ai_engine.connectors.base import ConnectorError
from ai_engine.connectors.store import ConnectorStore, DuplicateConnector, SyncRunning
from ai_engine.connectors.sync import SyncService
from ai_engine.ingestion.api import jsonable
from ai_engine.ingestion.store import IngestionStore
from ai_engine.llm.api import Org, problem
from ai_engine.observability import correlation_id_var


@dataclass
class ConnectorContext:
    store: ConnectorStore
    sync: SyncService
    ingestion: IngestionStore


def cctx(request: Request) -> ConnectorContext:
    context: ConnectorContext | None = getattr(request.app.state, "connectors", None)
    if context is None:
        raise HTTPException(503, "Connectors are not available (no database configured).")
    return context


Cctx = Annotated[ConnectorContext, Depends(cctx)]


class ConnectorIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["web", "github", "folder"]
    config: dict[str, Any]
    credential: str | None = Field(default=None, min_length=1, max_length=4000)


class ConnectorPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    config: dict[str, Any] | None = None
    credential: str | None = Field(default=None, min_length=1, max_length=4000)
    clear_credential: bool = False


def _out(c: dict[str, Any]) -> dict[str, Any]:
    out = jsonable(c)
    if isinstance(c.get("last_sync"), dict):
        out["last_sync"] = c["last_sync"]
    return out


def build_connector_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["connectors"])

    @router.get("/connector-options", response_model=None)
    async def options(c: Cctx) -> Response:
        return JSONResponse({"folder_roots": c.sync.folder_roots, "kinds": ["web", "github", "folder"]})

    @router.get("/knowledge-bases/{kb_id}/connectors", response_model=None)
    async def list_connectors(kb_id: UUID, org: Org, c: Cctx) -> Response:
        if await c.ingestion.get_kb(org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        return JSONResponse({"data": [_out(x) for x in await c.store.list_connectors(org, kb_id)]})

    @router.post("/knowledge-bases/{kb_id}/connectors", status_code=201, response_model=None)
    async def create(kb_id: UUID, body: ConnectorIn, org: Org, c: Cctx) -> Response:
        if await c.ingestion.get_kb(org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        connector_id = uuid4()
        try:
            config = c.sync.validate(body.kind, body.config)
            secret = c.sync.secret_for(org, connector_id, body.credential) if body.credential else None
            if secret and body.kind != "github":
                return problem(
                    400, "Invalid request", "Only GitHub connectors take a credential.", "invalid_request"
                )
            created = await c.store.create(
                org, connector_id, kb_id, body.name.strip(), body.kind, config, secret
            )
        except ConnectorError as exc:
            return problem(400, "Connector rejected", exc.message, exc.code)
        except DuplicateConnector:
            return problem(409, "Name taken", "A connector with this name already exists here.", "duplicate")
        return JSONResponse(_out(created), status_code=201)

    @router.get("/connectors/{connector_id}", response_model=None)
    async def get(connector_id: UUID, org: Org, c: Cctx) -> Response:
        found = await c.store.get(org, connector_id)
        if found is None:
            return problem(404, "Not found", "No such connector.", "not_found")
        out = _out(found)
        out["syncs"] = [jsonable(s) for s in await c.store.syncs(org, connector_id)]
        return JSONResponse(out)

    @router.get("/connectors/{connector_id}/items", response_model=None)
    async def items(
        connector_id: UUID, org: Org, c: Cctx, limit: Annotated[int, Query(ge=1, le=1000)] = 200
    ) -> Response:
        if await c.store.get(org, connector_id) is None:
            return problem(404, "Not found", "No such connector.", "not_found")
        return JSONResponse({"data": [jsonable(i) for i in await c.store.items(org, connector_id, limit)]})

    @router.patch("/connectors/{connector_id}", response_model=None)
    async def update(connector_id: UUID, body: ConnectorPatch, org: Org, c: Cctx) -> Response:
        found = await c.store.get(org, connector_id)
        if found is None:
            return problem(404, "Not found", "No such connector.", "not_found")
        try:
            config = c.sync.validate(found["kind"], body.config) if body.config is not None else None
            secret = c.sync.secret_for(org, connector_id, body.credential) if body.credential else None
            await c.store.update(
                org,
                connector_id,
                name=body.name,
                config=config,
                credential=secret,
                clear_credential=body.clear_credential,
            )
        except ConnectorError as exc:
            return problem(400, "Connector rejected", exc.message, exc.code)
        except DuplicateConnector:
            return problem(409, "Name taken", "A connector with this name already exists here.", "duplicate")
        updated = await c.store.get(org, connector_id)
        assert updated is not None
        return JSONResponse(_out(updated))

    @router.delete("/connectors/{connector_id}", status_code=204, response_model=None)
    async def delete(
        connector_id: UUID, request: Request, org: Org, c: Cctx, delete_documents: bool = False
    ) -> Response:
        docs = await c.store.delete(org, connector_id)
        if docs is None:
            return problem(404, "Not found", "No such connector.", "not_found")
        if delete_documents:
            objects = request.app.state.ingestion.objects
            for doc_id in docs:
                if await c.ingestion.delete_document(org, doc_id):
                    objects.delete_document(org, doc_id)
        return Response(status_code=204)

    @router.post("/connectors/{connector_id}/sync", status_code=202, response_model=None)
    async def sync(connector_id: UUID, org: Org, c: Cctx, wait: bool = False) -> Response:
        found = await c.store.get(org, connector_id)
        if found is None:
            return problem(404, "Not found", "No such connector.", "not_found")
        try:
            sync_id = await c.sync.start(org, found, correlation_id_var.get(), wait=wait)
        except SyncRunning:
            return problem(
                409, "Sync running", "A sync of this connector is already running.", "sync_running"
            )
        latest = next(s for s in await c.store.syncs(org, connector_id, 5) if s["id"] == sync_id)
        return JSONResponse(jsonable(latest), status_code=200 if wait else 202)

    return router
