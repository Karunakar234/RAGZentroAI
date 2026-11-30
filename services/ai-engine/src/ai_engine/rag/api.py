"""Internal conversational RAG API (called by the api-gateway)."""

from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from ai_engine.ingestion.api import jsonable
from ai_engine.ingestion.store import IngestionStore
from ai_engine.llm.api import Org, problem
from ai_engine.llm.types import MAX_FALLBACKS, split_model_id
from ai_engine.memory.api import User
from ai_engine.observability import correlation_id_var
from ai_engine.prompts.api import PromptError, PromptRef, prompt_store, resolve
from ai_engine.rag.service import ChatTurn, RagService, collect
from ai_engine.rag.store import ConversationStore
from ai_engine.retrieval.schemas import FiltersIn, StrategyName


@dataclass
class RagContext:
    service: RagService
    conversations: ConversationStore
    ingestion: IngestionStore


def rctx(request: Request) -> RagContext:
    context: RagContext | None = getattr(request.app.state, "rag", None)
    if context is None:
        raise HTTPException(503, "Knowledge chat is not available (no database configured).")
    return context


Rctx = Annotated[RagContext, Depends(rctx)]


class ChatIn(BaseModel):
    message: str = Field(default="", max_length=8000)
    prompt: PromptRef | None = None  # v0.15: use a stored prompt (rendered) as the message
    model: str = Field(min_length=3, max_length=200)
    fallback_models: list[str] = Field(default_factory=list, max_length=MAX_FALLBACKS)
    conversation_id: UUID | None = None
    k: int = Field(default=5, ge=1, le=20)
    min_score: float = Field(default=0.25, ge=0, le=1)
    temperature: float | None = Field(default=0.2, ge=0, le=2)
    max_tokens: int | None = Field(default=1024, ge=1, le=8192)
    stream: bool = True
    strategy: StrategyName | None = None  # default: the knowledge base's setting (or the router's choice)
    filters: FiltersIn = Field(default_factory=FiltersIn)
    routing: Literal["off", "auto", "expand"] = "auto"
    knowledge_base_ids: list[UUID] = Field(
        default_factory=list, max_length=4
    )  # extra knowledge bases to search
    history_budget_tokens: int = Field(default=1500, ge=0, le=16_000)
    context_budget_tokens: int = Field(default=3000, ge=300, le=32_000)
    # v0.7 corrective RAG
    corrective: Literal["off", "auto"] = "auto"
    max_retries: int = Field(default=1, ge=0, le=2)
    verify: Literal["off", "lexical", "model"] = "lexical"
    web_fallback: bool = False  # also needs RAGZ_WEB_SEARCH_URL on the server
    data: Literal["off", "auto"] = "auto"  # query the knowledge base's tables (v0.11)
    memory: Literal["off", "auto"] = "auto"  # recall and remember the user's own statements (v0.13)

    @field_validator("model")
    @classmethod
    def _qualified(cls, v: str) -> str:
        split_model_id(v)
        return v

    @field_validator("fallback_models")
    @classmethod
    def _qualified_all(cls, v: list[str]) -> list[str]:
        for m in v:
            split_model_id(m)
        return v

    @field_validator("message")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def _message_or_prompt(self) -> "ChatIn":
        if not self.message and self.prompt is None:
            raise ValueError("message must not be blank")
        return self


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("title must not be blank")
        return v


def export_markdown(conv: dict[str, Any], messages: list[dict[str, Any]]) -> str:
    """A readable transcript with each answer's sources. Message text is quoted as-is (it is the user's own
    data); markdown in it is not interpreted here."""
    lines = [
        f"# {conv['title']}",
        "",
        f"Model: {conv['model']} · Created: {conv['created_at'].isoformat()}",
        "",
    ]
    for m in messages:
        lines += [f"## {'You' if m['role'] == 'user' else 'Assistant'}", "", m["content"] or "", ""]
        cites = [c for c in (m.get("citations") or []) if c.get("cited", True)]
        if m["role"] == "assistant" and cites:
            lines.append("Sources:")
            lines += [
                f"- [{c.get('source')}] {c.get('title')}" + (f" ({c['url']})" if c.get("url") else "")
                for c in cites
            ]
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def answer_defaults(kb: dict[str, Any], body: ChatIn) -> tuple[int, float]:
    """k and min_score: the request's when it sets them, else the knowledge base's defaults (written by an
    approved evaluation promotion, v0.17), else the request defaults."""
    d = kb.get("answer_defaults") or {}
    k, min_score = body.k, body.min_score
    if "k" not in body.model_fields_set and isinstance(d.get("k"), int) and 1 <= d["k"] <= 20:
        k = d["k"]
    ms = d.get("min_score")
    if "min_score" not in body.model_fields_set and isinstance(ms, int | float) and 0 <= ms <= 1:
        min_score = float(ms)
    return k, min_score


def build_rag_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["chat"])

    @router.post("/knowledge-bases/{kb_id}/chat", response_model=None)
    async def chat(kb_id: UUID, body: ChatIn, org: Org, c: Rctx, user: User, request: Request) -> Response:
        kb = await c.ingestion.get_kb(org, kb_id)
        if kb is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        message = body.message
        if body.prompt is not None:
            try:
                message = await resolve(prompt_store(request), org, body.prompt)
            except PromptError as exc:
                return problem(exc.status, "Cannot use the prompt", exc.detail, "invalid_request")
        if body.conversation_id is not None:
            conv = await c.conversations.get(org, body.conversation_id)
            if conv is None or conv["knowledge_base_id"] != kb_id:
                return problem(404, "Not found", "No such conversation in this knowledge base.", "not_found")
        extra: list[dict[str, Any]] = []
        for other_id in dict.fromkeys(body.knowledge_base_ids):  # de-duplicated, order kept
            if other_id == kb_id:
                continue
            other = await c.ingestion.get_kb(org, other_id)
            if other is None:
                return problem(404, "Not found", f"No such knowledge base: {other_id}.", "not_found")
            extra.append(other)
        k, min_score = answer_defaults(kb, body)
        turn = ChatTurn(
            knowledge_base=kb,
            message=message,
            model=body.model,
            fallback_models=body.fallback_models,
            conversation_id=body.conversation_id,
            k=k,
            min_score=min_score,
            temperature=body.temperature,
            max_tokens=body.max_tokens,
            strategy=body.strategy,
            filters=body.filters.to_filters(),
            routing=body.routing,
            extra_knowledge_bases=extra,
            history_budget_tokens=body.history_budget_tokens,
            context_budget_tokens=body.context_budget_tokens,
            corrective=body.corrective,
            max_retries=body.max_retries,
            verify=body.verify,
            web_fallback=body.web_fallback,
            data=body.data,
            memory=body.memory,
            user=user,
        )
        if (body.strategy or kb["retrieval_strategy"]) == "hybrid_rerank" and not kb["rerank_model"]:
            return problem(
                400, "No rerank model", "Set a rerank model on the knowledge base first.", "invalid_request"
            )
        events = c.service.chat(org, turn, correlation_id_var.get())
        if body.stream:
            return StreamingResponse(
                events,
                media_type="text/event-stream",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
        result = await collect(events)
        return JSONResponse(result, status_code=502 if result.get("status") == "error" else 200)

    @router.get("/conversations", response_model=None)
    async def list_conversations(
        org: Org,
        c: Rctx,
        knowledge_base_id: Annotated[UUID | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> Response:
        rows = await c.conversations.list_for(org, knowledge_base_id, limit)
        return JSONResponse({"data": [jsonable(r) for r in rows]})

    @router.get("/conversations/{conversation_id}", response_model=None)
    async def get_conversation(conversation_id: UUID, org: Org, c: Rctx) -> Response:
        conv = await c.conversations.get(org, conversation_id)
        if conv is None:
            return problem(404, "Not found", "No such conversation.", "not_found")
        messages = await c.conversations.messages(org, conversation_id)
        return JSONResponse(jsonable(conv) | {"messages": [jsonable(m) for m in messages]})

    @router.patch("/conversations/{conversation_id}", response_model=None)
    async def rename_conversation(conversation_id: UUID, body: RenameIn, org: Org, c: Rctx) -> Response:
        if not await c.conversations.rename(org, conversation_id, body.title):
            return problem(404, "Not found", "No such conversation.", "not_found")
        conv = await c.conversations.get(org, conversation_id)
        return JSONResponse(jsonable(conv or {}))

    @router.get("/conversations/{conversation_id}/export", response_model=None)
    async def export_conversation(
        conversation_id: UUID,
        org: Org,
        c: Rctx,
        format: Annotated[Literal["markdown", "json"], Query()] = "markdown",
    ) -> Response:
        conv = await c.conversations.get(org, conversation_id)
        if conv is None:
            return problem(404, "Not found", "No such conversation.", "not_found")
        messages = await c.conversations.messages(org, conversation_id)
        disposition = {
            "Content-Disposition": f'attachment; filename="conversation-{conversation_id}.'
            + ("md" if format == "markdown" else "json")
            + '"',
            "Cache-Control": "no-store",
        }
        if format == "json":
            return JSONResponse(
                jsonable(conv) | {"messages": [jsonable(m) for m in messages]}, headers=disposition
            )
        return Response(
            export_markdown(conv, messages), media_type="text/markdown; charset=utf-8", headers=disposition
        )

    @router.delete("/conversations/{conversation_id}", status_code=204, response_model=None)
    async def delete_conversation(conversation_id: UUID, org: Org, c: Rctx) -> Response:
        if not await c.conversations.delete(org, conversation_id):
            return problem(404, "Not found", "No such conversation.", "not_found")
        return Response(status_code=204)

    return router
