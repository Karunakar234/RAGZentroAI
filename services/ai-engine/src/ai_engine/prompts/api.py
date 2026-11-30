"""Internal prompt-library API (v0.15) and the helper chat and agents use to render a stored prompt."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ai_engine.llm.api import Org, problem
from ai_engine.prompts.render import TemplateError, check, render
from ai_engine.prompts.store import DuplicateName, PromptStore


class PromptRef(BaseModel):
    """Use a stored prompt as the message: its (latest or given) version rendered with these values."""

    id: UUID
    version: int | None = Field(default=None, ge=1)
    variables: dict[str, str] = Field(default_factory=dict, max_length=20)


class PromptError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


async def resolve(store: PromptStore | None, org: UUID, ref: PromptRef) -> str:
    """The rendered user message, or PromptError with a client-safe message."""
    if store is None:
        raise PromptError(503, "The prompt library is not available.")
    row = await store.version(org, ref.id, ref.version)
    if row is None:
        raise PromptError(404, "No such prompt or version.")
    try:
        return render(row["template"], ref.variables)
    except TemplateError as exc:
        raise PromptError(400, str(exc)) from exc


def prompt_store(request: Request) -> PromptStore | None:
    return getattr(request.app.state, "prompts", None)


def pstore(request: Request) -> PromptStore:
    store = prompt_store(request)
    if store is None:
        raise HTTPException(503, "The prompt library is not available (no database configured).")
    return store


Store = Annotated[PromptStore, Depends(pstore)]


class PromptIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    template: str = Field(min_length=1, max_length=8000)
    note: str | None = Field(default=None, max_length=200)


class VersionIn(BaseModel):
    template: str = Field(min_length=1, max_length=8000)
    note: str | None = Field(default=None, max_length=200)


class PromptPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class RenderIn(BaseModel):
    version: int | None = Field(default=None, ge=1)
    variables: dict[str, str] = Field(default_factory=dict, max_length=20)


def _public(row: dict[str, Any]) -> dict[str, Any]:
    latest = row.get("latest") or {}
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "description": row["description"],
        "version": latest.get("version"),
        "template": latest.get("template"),
        "variables": latest.get("variables") or [],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


def _version(v: dict[str, Any]) -> dict[str, Any]:
    return {**v, "created_at": v["created_at"].isoformat()}


def build_prompt_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["prompts"])

    def actor(x_actor: str | None) -> str:
        return (x_actor or "unknown")[:100]

    @router.get("/prompts", response_model=None)
    async def list_(
        org: Org,
        s: Store,
        q: Annotated[str | None, Query(max_length=100)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
    ) -> dict[str, Any]:
        return {
            "data": [
                _public(r) for r in await s.list_prompts(org, q.strip() if q and q.strip() else None, limit)
            ]
        }

    @router.post("/prompts", status_code=201, response_model=None)
    async def create(
        body: PromptIn, org: Org, s: Store, x_actor: Annotated[str | None, Header()] = None
    ) -> Any:
        try:
            names = check(body.template)
            pid = await s.create(
                org, body.name.strip(), body.description, body.template, names, body.note, actor(x_actor)
            )
        except TemplateError as exc:
            return problem(400, "Invalid template", str(exc), "invalid_request")
        except DuplicateName:
            return problem(409, "Conflict", "A prompt with this name already exists.", "conflict")
        row = await s.get(org, pid)
        assert row is not None
        return _public(row)

    @router.get("/prompts/{prompt_id}", response_model=None)
    async def get(prompt_id: UUID, org: Org, s: Store) -> Any:
        row = await s.get(org, prompt_id)
        if row is None:
            return problem(404, "Not found", "No such prompt.", "not_found")
        return {**_public(row), "versions": [_version(v) for v in await s.versions(org, prompt_id)]}

    @router.post("/prompts/{prompt_id}/versions", status_code=201, response_model=None)
    async def add_version(
        prompt_id: UUID, body: VersionIn, org: Org, s: Store, x_actor: Annotated[str | None, Header()] = None
    ) -> Any:
        try:
            names = check(body.template)
        except TemplateError as exc:
            return problem(400, "Invalid template", str(exc), "invalid_request")
        version = await s.add_version(org, prompt_id, body.template, names, body.note, actor(x_actor))
        if version is None:
            return problem(404, "Not found", "No such prompt.", "not_found")
        return {"version": version, "variables": names}

    @router.patch("/prompts/{prompt_id}", response_model=None)
    async def update(prompt_id: UUID, body: PromptPatch, org: Org, s: Store) -> Any:
        try:
            ok = await s.update(org, prompt_id, body.name.strip() if body.name else None, body.description)
        except DuplicateName:
            return problem(409, "Conflict", "A prompt with this name already exists.", "conflict")
        if not ok:
            return problem(404, "Not found", "No such prompt.", "not_found")
        row = await s.get(org, prompt_id)
        assert row is not None
        return _public(row)

    @router.delete("/prompts/{prompt_id}", status_code=204, response_model=None)
    async def delete(prompt_id: UUID, org: Org, s: Store) -> Response:
        if not await s.delete(org, prompt_id):
            return problem(404, "Not found", "No such prompt.", "not_found")
        return Response(status_code=204)

    @router.post("/prompts/{prompt_id}/render", response_model=None)
    async def render_(prompt_id: UUID, body: RenderIn, org: Org, s: Store) -> Any:
        try:
            text = await resolve(
                s, org, PromptRef(id=prompt_id, version=body.version, variables=body.variables)
            )
        except PromptError as exc:
            return problem(
                exc.status,
                "Cannot render",
                exc.detail,
                "invalid_request" if exc.status == 400 else "not_found",
            )
        return {"text": text}

    return router
