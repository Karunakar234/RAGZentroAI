"""RAGZentro as an MCP server (Streamable HTTP, POST only): other applications (e.g. ApplyZentro) can list
knowledge bases, search them and get cited answers as MCP tools.

Reached through the api-gateway, which authenticates the caller (API key → organization), checks the
`Origin` header and forwards the organization; this engine route is internal like every other one.

Both protocol eras are served: modern 2026-07-28 requests (per-request `_meta`, `server/discover`, header
checks: `MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`) and the 2025-xx `initialize` handshake (stateless:
no session ids are issued). Every tool is read-only; `ask_knowledge_base` does store the conversation, like
a chat in the web app.
"""

import base64
import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from ai_engine import __version__
from ai_engine.llm.api import Org
from ai_engine.llm.errors import ProviderError
from ai_engine.llm.types import split_model_id
from ai_engine.mcp.client import HANDSHAKE_VERSIONS, MODERN_VERSION
from ai_engine.mcp.schema import validate
from ai_engine.observability import correlation_id_var

SERVER_INFO = {"name": "ragzentro", "title": "RAGZentro AI", "version": __version__}
INSTRUCTIONS = (
    "Search the organization's knowledge bases and get answers that cite their sources. "
    "Call list_knowledge_bases first to get ids."
)
UUID_SCHEMA = {"type": "string", "minLength": 36, "maxLength": 36}
TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_knowledge_bases",
        "title": "List knowledge bases",
        "description": "List the knowledge bases you can search, with their ids and document counts.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "search_knowledge_base",
        "title": "Search a knowledge base",
        "description": "Find the passages of a knowledge base most relevant to a query (hybrid search).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "knowledge_base_id": UUID_SCHEMA,
                "query": {"type": "string", "minLength": 2, "maxLength": 1000},
                "k": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["knowledge_base_id", "query"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "ask_knowledge_base",
        "title": "Ask a knowledge base",
        "description": "Answer a question from a knowledge base's documents, citing them; says so when they "
        "do not contain the answer.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "knowledge_base_id": UUID_SCHEMA,
                "question": {"type": "string", "minLength": 2, "maxLength": 4000},
                "model": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 200,
                    "description": "e.g. ollama/qwen3:8b",
                },
            },
            "required": ["knowledge_base_id", "question", "model"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
]
CACHE = {"ttlMs": 60_000, "cacheScope": "private"}


def _rpc_error(rid: Any, code: int, message: str, status: int, data: Any = None) -> JSONResponse:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return JSONResponse({"jsonrpc": "2.0", "id": rid, "error": err}, status_code=status)


def _decode(value: str) -> str:
    if value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode()
        except (ValueError, UnicodeDecodeError):
            return "\x00invalid"
    return value


def _text(result: Any, is_error: bool = False) -> dict[str, Any]:
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    out: dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if not isinstance(result, str):
        out["structuredContent"] = result
    return out


def build_mcp_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["mcp"])

    @router.get("/mcp", include_in_schema=False)
    @router.delete("/mcp", include_in_schema=False)
    async def no_stream() -> Response:  # no standalone streams or sessions
        return Response(status_code=405, headers={"Allow": "POST"})

    @router.post("/mcp", response_model=None)
    async def mcp(request: Request, org: Org) -> Response:
        if request.headers.get("origin"):
            # browsers never call the engine; the gateway checks Origin on the public route
            return _rpc_error(None, -32600, "Origin not allowed", 403)
        try:
            msg = json.loads(await request.body())
        except ValueError:
            return _rpc_error(None, -32700, "Parse error", 400)
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return _rpc_error(None, -32600, "Invalid request", 400)
        method, rid = msg["method"], msg.get("id")
        raw_params = msg.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        if rid is None:  # a notification (initialized, cancelled): accepted, nothing to do
            return Response(status_code=202)
        raw_meta = params.get("_meta")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        version = meta.get("io.modelcontextprotocol/protocolVersion")
        modern = version is not None or method == "server/discover"
        if modern:
            header = request.headers.get("mcp-protocol-version")
            if version is None:
                version = header
            if version != MODERN_VERSION:
                return _rpc_error(
                    rid,
                    -32022,
                    "Unsupported protocol version",
                    400,
                    {"supported": [MODERN_VERSION, *HANDSHAKE_VERSIONS], "requested": version},
                )
            if header != version or request.headers.get("mcp-method") != method:
                return _rpc_error(rid, -32020, "Header mismatch: MCP-Protocol-Version or Mcp-Method", 400)
            if method == "tools/call" and _decode(request.headers.get("mcp-name", "")) != params.get("name"):
                return _rpc_error(rid, -32020, "Header mismatch: Mcp-Name", 400)
        elif method != "initialize":
            header = request.headers.get("mcp-protocol-version")
            if header is not None and header not in HANDSHAKE_VERSIONS:
                return _rpc_error(rid, -32600, "Unsupported protocol version", 400)

        def ok(result: dict[str, Any]) -> JSONResponse:
            if modern:
                result = {
                    **result,
                    "resultType": "complete",
                    "_meta": {"io.modelcontextprotocol/serverInfo": SERVER_INFO},
                }
            return JSONResponse({"jsonrpc": "2.0", "id": rid, "result": result})

        if method == "server/discover":
            return ok(
                {
                    "supportedVersions": [MODERN_VERSION, *HANDSHAKE_VERSIONS],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                    "instructions": INSTRUCTIONS,
                    **CACHE,
                }
            )
        if method == "initialize":
            asked = params.get("protocolVersion")
            chosen = asked if asked in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[0]
            return ok(
                {
                    "protocolVersion": chosen,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                    "instructions": INSTRUCTIONS,
                }
            )
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": TOOLS, **(CACHE if modern else {})})
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            tool = next((t for t in TOOLS if t["name"] == name), None)
            if tool is None:
                return _rpc_error(rid, -32602, f"Unknown tool: {str(name)[:100]}", 200)
            if not isinstance(args, dict) or (errors := validate(tool["inputSchema"], args)):
                return ok(
                    _text(
                        "Invalid arguments: "
                        + "; ".join(errors if isinstance(args, dict) else ["not an object"]),
                        True,
                    )
                )
            return ok(await _call(request, org, str(name), args))
        return _rpc_error(rid, -32601, "Method not found", 404 if modern else 200)

    return router


async def _call(request: Request, org: UUID, name: str, args: dict[str, Any]) -> dict[str, Any]:
    ingestion = getattr(request.app.state, "ingestion", None)
    rag = getattr(request.app.state, "rag", None)
    if ingestion is None or rag is None:
        return _text("The knowledge service is not available.", True)
    if name == "list_knowledge_bases":
        kbs = await ingestion.store.list_kbs(org)
        return _text(
            {
                "knowledge_bases": [
                    {
                        "id": str(k["id"]),
                        "name": k["name"],
                        "description": k.get("description"),
                        "documents": k.get("document_count"),
                    }
                    for k in kbs
                ]
            }
        )
    try:
        kb_id = UUID(args["knowledge_base_id"])
    except ValueError:
        return _text("knowledge_base_id is not a valid id.", True)
    kb = await ingestion.store.get_kb(org, kb_id)
    if kb is None:
        return _text("No such knowledge base.", True)
    cid = correlation_id_var.get()
    from ai_engine.rag.service import ChatTurn, collect
    from ai_engine.retrieval.retriever import Params

    try:
        if name == "search_knowledge_base":
            params = Params.for_kb(kb, k=int(args.get("k") or 5))
            if params.strategy == "hybrid_rerank" and not params.rerank_model:
                params = Params.for_kb(kb, strategy="hybrid", k=int(args.get("k") or 5))
            result = await ingestion.retriever.search(org, kb, args["query"], params, cid)
            return _text(
                {
                    "query": args["query"],
                    "results": [
                        {
                            "title": h["title"],
                            "document_id": str(h["document_id"]),
                            "chunk_index": h["chunk_index"],
                            "page": h.get("page_number"),
                            "score": round(float(h["score"]), 4),
                            "text": h["content"][:1500],
                        }
                        for h in result.hits
                    ],
                }
            )
        try:
            split_model_id(args["model"])
        except ValueError:
            return _text("model must look like provider/model, e.g. ollama/qwen3:8b.", True)
        turn = ChatTurn(knowledge_base=kb, message=args["question"], model=args["model"])
        out = await collect(rag.service.chat(org, turn, cid))
    except ProviderError as exc:
        return _text(f"The model or embedding provider failed ({exc.code}).", True)
    if out.get("status") == "error":
        return _text("The answer could not be generated.", True)
    return _text(
        {
            "answer": out.get("answer", ""),
            "status": out.get("status"),
            "citations": [
                {
                    "source": c.get("source"),
                    "title": c.get("title"),
                    "document_id": c.get("document_id"),
                    "page": c.get("page"),
                    "excerpt": c.get("excerpt"),
                }
                for c in out.get("citations") or []
            ],
            "conversation_id": out.get("conversation_id"),
        }
    )
