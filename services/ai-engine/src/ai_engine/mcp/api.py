"""Internal API for MCP servers and tools (called by the api-gateway). Tokens are write-only."""

from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ai_engine.ingestion.api import jsonable
from ai_engine.llm.api import Org, problem
from ai_engine.mcp.client import McpError
from ai_engine.mcp.service import McpService
from ai_engine.mcp.store import DuplicateServer, McpStore


@dataclass
class McpContext:
    store: McpStore
    service: McpService


def mctx(request: Request) -> McpContext:
    context: McpContext | None = getattr(request.app.state, "mcp", None)
    if context is None:
        raise HTTPException(503, "MCP is not available (no database configured).")
    return context


Mctx = Annotated[McpContext, Depends(mctx)]


class ServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    transport: Literal["http", "stdio"]
    url: str | None = Field(default=None, max_length=2000)
    command_key: str | None = Field(default=None, max_length=64)
    token: str | None = Field(default=None, min_length=1, max_length=4000)


class ServerPatch(BaseModel):
    enabled: bool


class ToolPatch(BaseModel):
    enabled: bool | None = None
    read_only: bool | None = None


def _server(s: dict[str, Any]) -> dict[str, Any]:
    out = jsonable({k: v for k, v in s.items() if k != "tools"})
    out["tools"] = [jsonable(t) for t in s.get("tools", [])]
    return out


def build_mcp_admin_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["mcp"])

    @router.get("/mcp-servers", response_model=None)
    async def list_servers(org: Org, c: Mctx) -> Response:
        return JSONResponse(
            {
                "data": [_server(s) for s in await c.store.list_servers(org)],
                "local_servers": [
                    {"key": k, "description": v.description} for k, v in c.service.stdio.items()
                ],
            }
        )

    @router.post("/mcp-servers", status_code=201, response_model=None)
    async def create(body: ServerIn, org: Org, c: Mctx) -> Response:
        try:
            server = await c.service.create(
                org, body.name, body.transport, body.url, body.command_key, body.token
            )
        except DuplicateServer:
            return problem(409, "Name taken", "An MCP server with this name already exists.", "duplicate")
        except McpError as exc:
            return problem(400, "MCP server rejected", exc.message, exc.code)
        return JSONResponse(_server(server), status_code=201)

    @router.post("/mcp-servers/{server_id}/refresh", response_model=None)
    async def refresh(server_id: UUID, org: Org, c: Mctx) -> Response:
        try:
            return JSONResponse(_server(await c.service.refresh(org, server_id)))
        except LookupError:
            return problem(404, "Not found", "No such MCP server.", "not_found")

    @router.patch("/mcp-servers/{server_id}", response_model=None)
    async def update_server(server_id: UUID, body: ServerPatch, org: Org, c: Mctx) -> Response:
        if await c.store.get_server(org, server_id) is None:
            return problem(404, "Not found", "No such MCP server.", "not_found")
        await c.store.update_server(org, server_id, enabled=body.enabled)
        server = next(s for s in await c.store.list_servers(org) if s["id"] == server_id)
        return JSONResponse(_server(server))

    @router.delete("/mcp-servers/{server_id}", status_code=204, response_model=None)
    async def delete(server_id: UUID, org: Org, c: Mctx) -> Response:
        if not await c.store.delete_server(org, server_id):
            return problem(404, "Not found", "No such MCP server.", "not_found")
        return Response(status_code=204)

    @router.patch("/mcp-tools/{tool_id}", response_model=None)
    async def update_tool(tool_id: UUID, body: ToolPatch, org: Org, c: Mctx) -> Response:
        tool = await c.store.update_tool(org, tool_id, body.enabled, body.read_only)
        if tool is None:
            return problem(404, "Not found", "No such MCP tool.", "not_found")
        return JSONResponse(jsonable(tool))

    return router
