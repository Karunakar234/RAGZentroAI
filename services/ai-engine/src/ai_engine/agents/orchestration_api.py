"""Internal multi-agent API (v0.14): plan a task, review or edit the plan, follow the agents live, decide
approvals, stop, resume after a restart and read the execution tree."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from ai_engine.agents.api import as_sse, collect
from ai_engine.agents.orchestrator import (
    OrchestrationBudgets,
    OrchestratorService,
    PlanStep,
    orchestration_public,
)
from ai_engine.agents.runner import BudgetsIn
from ai_engine.ingestion.store import IngestionStore
from ai_engine.llm.api import Org, problem
from ai_engine.llm.types import split_model_id
from ai_engine.memory.api import User
from ai_engine.observability import correlation_id_var


def octx(request: Request) -> tuple[OrchestratorService, IngestionStore]:
    context = getattr(request.app.state, "agents", None)
    if context is None or getattr(context, "orchestrator", None) is None:
        raise HTTPException(503, "Multi-agent runs are not available (no database configured).")
    return context.orchestrator, context.ingestion


Octx = Annotated[tuple[OrchestratorService, IngestionStore], Depends(octx)]


class OrchestrationIn(BaseModel):
    task: str = Field(min_length=1, max_length=4000)
    model: str = Field(min_length=3, max_length=200)
    budgets: OrchestrationBudgets = Field(default_factory=OrchestrationBudgets)
    agent_budgets: BudgetsIn = Field(default_factory=BudgetsIn)
    review_plan: bool = False  # pause after planning so a human can edit or approve the plan
    min_score: float = Field(default=0.3, ge=0, le=1)
    verify: Literal["off", "lexical", "model"] = "lexical"
    temperature: float | None = Field(default=0.2, ge=0, le=2)
    max_tokens: int | None = Field(default=1024, ge=1, le=8192)
    context_budget_tokens: int = Field(default=4000, ge=300, le=32_000)
    web_search: bool = False
    stream: bool = True

    @field_validator("model")
    @classmethod
    def _qualified(cls, v: str) -> str:
        split_model_id(v)
        return v

    @field_validator("task")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("task must not be blank")
        return v.strip()


class PlanIn(BaseModel):
    steps: list[PlanStep] | None = None  # None approves the plan as it is
    stream: bool = True


class DecisionIn(BaseModel):
    approve: bool
    stream: bool = True


class ResumeIn(BaseModel):
    stream: bool = True


async def respond(events: Any, stream: bool) -> Response:
    async def guarded() -> Any:
        try:
            async for e in events:
                yield e
        except LookupError:
            yield "error", {"code": "conflict", "message": "This orchestration cannot be continued that way."}

    if stream:
        from fastapi.responses import StreamingResponse

        return StreamingResponse(
            as_sse(guarded()),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    result = await collect(guarded())
    failed = (result.get("run") or {}).get("status") == "failed"
    return JSONResponse(result, status_code=502 if failed else 200)


def build_orchestration_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["multi-agent"])

    @router.post("/knowledge-bases/{kb_id}/orchestrations", response_model=None)
    async def start(kb_id: UUID, body: OrchestrationIn, org: Org, c: Octx, user: User) -> Response:
        service, ingestion = c
        kb = await ingestion.get_kb(org, kb_id)
        if kb is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        if body.web_search and service.agents.web is None:
            return problem(
                400, "Web search not configured", "Set RAGZ_WEB_SEARCH_URL first.", "invalid_request"
            )
        options = body.model_dump(
            include={
                "review_plan",
                "min_score",
                "verify",
                "temperature",
                "max_tokens",
                "context_budget_tokens",
                "web_search",
            }
        )
        options["user"] = user
        events = service.start(
            org,
            kb,
            body.task,
            body.model,
            body.budgets,
            body.agent_budgets,
            options,
            correlation_id_var.get(),
        )
        return await respond(events, body.stream)

    @router.get("/orchestrations", response_model=None)
    async def list_(
        org: Org,
        c: Octx,
        knowledge_base_id: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> dict[str, Any]:
        rows = await c[0].store.list(org, knowledge_base_id, limit)
        return {"data": [orchestration_public(r) for r in rows]}

    @router.get("/orchestrations/{oid}", response_model=None)
    async def get(oid: UUID, org: Org, c: Octx) -> Response:
        tree = await c[0].tree(org, oid)
        if tree is None:
            return problem(404, "Not found", "No such orchestration.", "not_found")
        return JSONResponse(tree)

    @router.post("/orchestrations/{oid}/plan", response_model=None)
    async def plan(oid: UUID, body: PlanIn, org: Org, c: Octx) -> Response:
        row = await c[0].store.get(org, oid)
        if row is None or row["status"] != "awaiting_plan":
            return problem(409, "Conflict", "This orchestration is not waiting for a plan.", "conflict")
        try:
            events = c[0].approve_plan(org, oid, body.steps, correlation_id_var.get())
            first = await anext(events)
        except ValueError as exc:  # a human-edited plan that breaks the rules (safe, fixed messages)
            return problem(400, "Invalid plan", str(exc), "invalid_request")
        except LookupError:
            return problem(409, "Conflict", "This orchestration is not waiting for a plan.", "conflict")

        async def chained() -> Any:
            yield first
            async for e in events:
                yield e

        return await respond(chained(), body.stream)

    @router.post("/orchestrations/{oid}/approvals/{approval_id}", response_model=None)
    async def decide(
        oid: UUID,
        approval_id: UUID,
        body: DecisionIn,
        org: Org,
        c: Octx,
        x_actor: Annotated[str | None, Header()] = None,
    ) -> Response:
        row = await c[0].store.get(org, oid)
        if row is None or row["status"] != "awaiting_approval":
            return problem(404, "Not found", "No such pending approval on this orchestration.", "not_found")
        events = c[0].decide(
            org, oid, approval_id, body.approve, (x_actor or "unknown")[:100], correlation_id_var.get()
        )
        return await respond(events, body.stream)

    @router.post("/orchestrations/{oid}/resume", response_model=None)
    async def resume(oid: UUID, body: ResumeIn, org: Org, c: Octx) -> Response:
        return await respond(c[0].resume(org, oid, correlation_id_var.get()), body.stream)

    @router.post("/orchestrations/{oid}/stop", response_model=None)
    async def stop(oid: UUID, org: Org, c: Octx) -> Response:
        if not await c[0].stop(org, oid):
            return problem(409, "Conflict", "This orchestration has already finished.", "conflict")
        return JSONResponse(await c[0].public(org, oid))

    @router.delete("/orchestrations/{oid}", status_code=204, response_model=None)
    async def delete(oid: UUID, org: Org, c: Octx) -> Response:
        if not await c[0].store.delete(org, oid):
            return problem(404, "Not found", "No such orchestration.", "not_found")
        return Response(status_code=204)

    return router
