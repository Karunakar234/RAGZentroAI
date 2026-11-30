"""Internal memory API (called by the api-gateway): a user's own memories and settings.

The user is the gateway's authenticated principal, passed as `X-Actor` (the same header approvals use); it is
never taken from the request body. Without the header (direct engine calls in development) the user is
"default".
"""

import re
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ai_engine.ingestion.api import jsonable
from ai_engine.llm.api import Org, problem
from ai_engine.memory.service import MemoryService
from ai_engine.memory.store import MemoryStore
from ai_engine.observability import correlation_id_var

USER = re.compile(r"^[A-Za-z0-9_.:@-]{1,100}$")


def user_key(x_actor: Annotated[str | None, Header()] = None) -> str:
    if x_actor is None:
        return "default"
    if not USER.match(x_actor):
        raise HTTPException(400, "invalid user")
    return x_actor


User = Annotated[str, Depends(user_key)]


@dataclass
class MemoryContext:
    store: MemoryStore
    service: MemoryService


def mctx(request: Request) -> MemoryContext:
    context: MemoryContext | None = getattr(request.app.state, "memory", None)
    if context is None:
        raise HTTPException(503, "Memory is not available (no database configured).")
    return context


Mctx = Annotated[MemoryContext, Depends(mctx)]


class MemoryPatch(BaseModel):
    content: str = Field(min_length=3, max_length=1000)
    embedding_model: str | None = Field(default=None, max_length=200)


class SettingsIn(BaseModel):
    paused: bool | None = None
    recall: bool | None = None


def _public(m: dict[str, Any]) -> dict[str, Any]:
    return jsonable({k: v for k, v in m.items() if k not in ("normalized", "embedding")})


def build_memory_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["memory"])

    @router.get("/memories", response_model=None)
    async def list_memories(
        org: Org,
        user: User,
        c: Mctx,
        q: Annotated[str | None, Query(max_length=200)] = None,
        kind: Literal["fact", "summary", "episode"] | None = None,
        history: bool = False,
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
    ) -> Response:
        rows = await c.store.list_memories(org, user, q.strip() if q else None, kind, history, limit)
        return JSONResponse(
            {"data": [_public(r) for r in rows], "settings": await c.store.settings(org, user)}
        )

    @router.get("/memories/export", response_model=None)
    async def export(org: Org, user: User, c: Mctx) -> Response:
        rows = await c.store.list_memories(org, user, None, None, True, 10_000)
        return JSONResponse(
            {
                "user": user,
                "memories": [_public(r) for r in rows],
                "settings": await c.store.settings(org, user),
            },
            headers={"Content-Disposition": 'attachment; filename="memories.json"'},
        )

    @router.patch("/memories/{memory_id}", response_model=None)
    async def edit(memory_id: UUID, body: MemoryPatch, org: Org, user: User, c: Mctx) -> Response:
        try:
            new_id = await c.service.edit(
                org, user, memory_id, body.content.strip(), body.embedding_model, correlation_id_var.get()
            )
        except ValueError as exc:
            return problem(400, "Not stored", str(exc), "looks_secret")
        if new_id is None:
            return problem(
                404, "Not found", "No such active memory (or the same text already exists).", "not_found"
            )
        found = await c.store.get(org, user, new_id)
        assert found is not None
        return JSONResponse(_public(found))

    @router.delete("/memories/{memory_id}", status_code=204, response_model=None)
    async def delete(memory_id: UUID, org: Org, user: User, c: Mctx) -> Response:
        if not await c.store.delete(org, user, memory_id):
            return problem(404, "Not found", "No such memory.", "not_found")
        return Response(status_code=204)

    @router.delete("/memories", response_model=None)
    async def delete_all(org: Org, user: User, c: Mctx) -> Response:
        return JSONResponse({"deleted": await c.store.delete_all(org, user)})

    @router.get("/memory-settings", response_model=None)
    async def get_settings(org: Org, user: User, c: Mctx) -> Response:
        return JSONResponse(await c.store.settings(org, user))

    @router.put("/memory-settings", response_model=None)
    async def put_settings(body: SettingsIn, org: Org, user: User, c: Mctx) -> Response:
        return JSONResponse(await c.store.save_settings(org, user, body.paused, body.recall))

    return router
