"""Internal agent API (called by the api-gateway): start a run, follow it live, inspect its history and
decide approvals."""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from ai_engine.agents.runner import AgentService, BudgetsIn, RunOptions, run_public, step_public
from ai_engine.agents.store import AgentStore
from ai_engine.ingestion.api import jsonable
from ai_engine.ingestion.store import IngestionStore
from ai_engine.llm.api import Org, problem
from ai_engine.llm.types import split_model_id
from ai_engine.memory.api import User
from ai_engine.observability import correlation_id_var
from ai_engine.prompts.api import PromptError, PromptRef, prompt_store, resolve


@dataclass
class AgentContext:
    service: AgentService
    store: AgentStore
    ingestion: IngestionStore
    web_available: bool
    orchestrator: Any = None  # OrchestratorService (v0.14)


def actx(request: Request) -> AgentContext:
    context: AgentContext | None = getattr(request.app.state, "agents", None)
    if context is None:
        raise HTTPException(503, "Agents are not available (no database configured).")
    return context


Actx = Annotated[AgentContext, Depends(actx)]


class RunIn(BaseModel):
    question: str = Field(default="", max_length=8000)
    prompt: PromptRef | None = None  # v0.15: use a stored prompt (rendered) as the question
    model: str = Field(min_length=3, max_length=200)
    budgets: BudgetsIn = Field(default_factory=BudgetsIn)
    min_score: float = Field(default=0.3, ge=0, le=1)
    verify: Literal["off", "lexical", "model"] = "lexical"
    temperature: float | None = Field(default=0.2, ge=0, le=2)
    max_tokens: int | None = Field(default=1024, ge=1, le=8192)
    context_budget_tokens: int = Field(default=3000, ge=300, le=32_000)
    web_search: bool = False  # also needs RAGZ_WEB_SEARCH_URL on the server
    mcp: bool = True  # offer the organization's enabled MCP tools (v0.12)
    memory: bool = True  # use and record the user's memory (v0.13)
    stream: bool = True

    @field_validator("model")
    @classmethod
    def _qualified(cls, v: str) -> str:
        split_model_id(v)
        return v

    @field_validator("question")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def _question_or_prompt(self) -> "RunIn":
        if not self.question and self.prompt is None:
            raise ValueError("question must not be blank")
        return self


class DecisionIn(BaseModel):
    approve: bool
    stream: bool = False


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(jsonable(data), separators=(',', ':'))}\n\n"


async def as_sse(events: AsyncIterator[tuple[str, dict[str, Any]]]) -> AsyncIterator[str]:
    async for event, data in events:
        yield sse(event, data)


async def collect(events: AsyncIterator[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    result: dict[str, Any] = {"steps": []}
    async for event, data in events:
        if event == "step":
            result["steps"].append(data)
        elif event == "done":
            result["run"] = data
        else:
            result[event] = data
    return jsonable(result)


async def respond(events: AsyncIterator[tuple[str, dict[str, Any]]], stream: bool) -> Response:
    if stream:
        return StreamingResponse(
            as_sse(events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    result = await collect(events)
    failed = (result.get("run") or {}).get("status") == "failed"
    return JSONResponse(result, status_code=502 if failed else 200)


def build_agent_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["agents"])

    @router.post("/knowledge-bases/{kb_id}/agent-runs", response_model=None)
    async def start(kb_id: UUID, body: RunIn, org: Org, c: Actx, user: User, request: Request) -> Response:
        kb = await c.ingestion.get_kb(org, kb_id)
        if kb is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        question = body.question
        if body.prompt is not None:
            try:
                question = await resolve(prompt_store(request), org, body.prompt)
            except PromptError as exc:
                return problem(exc.status, "Cannot use the prompt", exc.detail, "invalid_request")
        if body.web_search and not c.web_available:
            return problem(
                400, "Web search not configured", "Set RAGZ_WEB_SEARCH_URL first.", "invalid_request"
            )
        options = RunOptions(
            min_score=body.min_score,
            verify=body.verify,
            temperature=body.temperature,
            max_tokens=body.max_tokens,
            context_budget_tokens=body.context_budget_tokens,
            web_search=body.web_search,
            mcp=body.mcp,
            memory=body.memory,
            user=user,
        )
        events = c.service.start(
            org, kb, question, body.model, body.budgets, options, correlation_id_var.get()
        )
        return await respond(events, body.stream)

    @router.get("/agent-runs", response_model=None)
    async def list_runs(
        org: Org,
        c: Actx,
        knowledge_base_id: Annotated[UUID | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> Response:
        rows = await c.store.list_runs(org, knowledge_base_id, limit)
        return JSONResponse({"data": [jsonable(r) for r in rows]})

    @router.get("/agent-runs/{run_id}", response_model=None)
    async def get_run(run_id: UUID, org: Org, c: Actx) -> Response:
        run = await c.store.get_run(org, run_id)
        if run is None:
            return problem(404, "Not found", "No such agent run.", "not_found")
        steps = await c.store.steps(org, run_id)
        approvals = await c.store.approvals(org, run_id)
        return JSONResponse(
            jsonable(
                run_public(run)
                | {
                    "options": run["options"],
                    "steps": [step_public(s) for s in steps],
                    "approvals": [{**a, "id": str(a["id"]), "step_id": str(a["step_id"])} for a in approvals],
                }
            )
        )

    @router.post("/agent-runs/{run_id}/approvals/{approval_id}", response_model=None)
    async def decide(
        run_id: UUID,
        approval_id: UUID,
        body: DecisionIn,
        org: Org,
        c: Actx,
        x_actor: Annotated[str | None, Header()] = None,
    ) -> Response:
        pending = await c.store.pending_approval(org, run_id)
        if pending is None or pending["id"] != approval_id:
            return problem(404, "Not found", "No such pending approval on this run.", "not_found")
        actor = (x_actor or "unknown")[:100]
        events = c.service.resume(org, run_id, approval_id, body.approve, actor, correlation_id_var.get())
        return await respond(_guard(events), body.stream)

    @router.delete("/agent-runs/{run_id}", status_code=204, response_model=None)
    async def delete(run_id: UUID, org: Org, c: Actx) -> Response:
        if not await c.store.delete_run(org, run_id):
            return problem(404, "Not found", "No such agent run.", "not_found")
        return Response(status_code=204)

    return router


async def _guard(
    events: AsyncIterator[tuple[str, dict[str, Any]]],
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """A concurrent decision on the same approval loses the race in the database; report it as an event."""
    try:
        async for e in events:
            yield e
    except LookupError:
        yield "error", {"code": "not_found", "message": "This approval was already decided."}
