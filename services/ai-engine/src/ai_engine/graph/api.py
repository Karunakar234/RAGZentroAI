"""Internal knowledge-graph API (called by the api-gateway): browse entities, relations and their source
passages, and build community summaries."""

from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from ai_engine.graph.communities import CommunityBuilder
from ai_engine.graph.store import GraphStore
from ai_engine.ingestion.api import jsonable
from ai_engine.ingestion.store import IngestionStore
from ai_engine.llm.api import Org, problem
from ai_engine.llm.types import split_model_id
from ai_engine.observability import correlation_id_var


@dataclass
class GraphContext:
    store: GraphStore
    builder: CommunityBuilder
    ingestion: IngestionStore


def gctx(request: Request) -> GraphContext:
    context: GraphContext | None = getattr(request.app.state, "graph", None)
    if context is None:
        raise HTTPException(503, "The knowledge graph is not available (no database configured).")
    return context


Gctx = Annotated[GraphContext, Depends(gctx)]


class BuildIn(BaseModel):
    model: str | None = Field(default=None, min_length=3, max_length=200)  # default: the graph model

    @field_validator("model")
    @classmethod
    def _qualified(cls, v: str | None) -> str | None:
        if v is not None:
            split_model_id(v)
        return v


def _community(c: dict[str, Any]) -> dict[str, Any]:
    return jsonable(c) | {
        "entity_ids": [str(x) for x in c["entity_ids"]],
        "chunk_ids": [str(x) for x in c["chunk_ids"]],
    }


def build_graph_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["graph"])

    async def kb_or_404(c: GraphContext, org: UUID, kb_id: UUID) -> dict[str, Any] | None:
        return await c.ingestion.get_kb(org, kb_id)

    @router.get("/knowledge-bases/{kb_id}/graph", response_model=None)
    async def stats(kb_id: UUID, org: Org, c: Gctx) -> Response:
        kb = await kb_or_404(c, org, kb_id)
        if kb is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        return JSONResponse({"graph_model": kb["graph_model"], **await c.store.stats(org, kb_id)})

    @router.get("/knowledge-bases/{kb_id}/graph/entities", response_model=None)
    async def entities(
        kb_id: UUID,
        org: Org,
        c: Gctx,
        q: Annotated[str | None, Query(max_length=200)] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> Response:
        if await kb_or_404(c, org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        rows = await c.store.entities(org, kb_id, q.strip() if q else None, limit)
        return JSONResponse({"data": [jsonable(r) for r in rows]})

    @router.get("/knowledge-bases/{kb_id}/graph/entities/{entity_id}", response_model=None)
    async def entity(kb_id: UUID, entity_id: UUID, org: Org, c: Gctx) -> Response:
        row = await c.store.entity(org, kb_id, entity_id)
        if row is None:
            return problem(404, "Not found", "No such entity in this knowledge base.", "not_found")
        return JSONResponse(jsonable(row))

    @router.get("/knowledge-bases/{kb_id}/graph/communities", response_model=None)
    async def communities(kb_id: UUID, org: Org, c: Gctx) -> Response:
        if await kb_or_404(c, org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        return JSONResponse({"data": [_community(r) for r in await c.store.communities(org, kb_id)]})

    @router.post("/knowledge-bases/{kb_id}/graph/communities", response_model=None)
    async def build(kb_id: UUID, body: BuildIn, org: Org, c: Gctx) -> Response:
        kb = await kb_or_404(c, org, kb_id)
        if kb is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        model = body.model or kb["graph_model"]
        if not model:
            return problem(
                400, "No graph model", "Set a graph model on the knowledge base first.", "invalid_request"
            )
        result = await c.builder.build(org, kb_id, model, correlation_id_var.get())
        rows = await c.store.communities(org, kb_id)
        return JSONResponse(
            {
                "built": result.built,
                "failed": result.failed,
                "skipped": result.skipped,
                "data": [_community(r) for r in rows],
            }
        )

    return router
