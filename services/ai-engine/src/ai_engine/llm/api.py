"""Internal model-gateway API (called by services/api-gateway, never by browsers).

All routes require the internal token (when configured) and an `X-Organization-ID` header that
the gateway sets after authenticating the caller. Errors follow RFC 9457 problem details and
never include upstream bodies, URLs or credentials.
"""

import asyncio
import re
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from ai_engine.llm.errors import ProviderError
from ai_engine.llm.providers.base import ProviderKind
from ai_engine.llm.registry import BUILTIN_OLLAMA, ProviderRegistry
from ai_engine.llm.secrets import SecretBox, SecretsUnavailable
from ai_engine.llm.service import AllModelsFailed, ModelService
from ai_engine.llm.stores import DuplicateProvider, ProviderRecord, ProviderStore
from ai_engine.llm.types import ChatRequest, EmbeddingRequest, ModelInfo
from ai_engine.llm.url_guard import UnsafeProviderUrl, validate_provider_url
from ai_engine.observability import correlation_id_var

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
STATUS_FOR_CODE = {
    "invalid_request": 400,
    "unknown_provider": 404,
    "model_not_found": 404,
    "provider_rate_limited": 429,
    "provider_timeout": 504,
}


@dataclass
class LlmContext:
    registry: ProviderRegistry
    service: ModelService
    store: ProviderStore | None
    box: SecretBox
    allow_private_urls: bool


def problem(status_code: int, title: str, detail: str, code: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        {
            "type": "about:blank",
            "title": title,
            "status": status_code,
            "detail": detail,
            "code": code,
            **extra,
        },
        status_code=status_code,
        media_type="application/problem+json",
    )


def provider_problem(exc: ProviderError) -> JSONResponse:
    attempts = exc.attempts if isinstance(exc, AllModelsFailed) else []
    return problem(
        STATUS_FOR_CODE.get(exc.code, 502), "Model provider error", exc.message, exc.code, attempts=attempts
    )


def ctx(request: Request) -> LlmContext:
    context: LlmContext = request.app.state.llm
    return context


def organization(x_organization_id: Annotated[str | None, Header()] = None) -> UUID:
    if not x_organization_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "X-Organization-ID header is required")
    try:
        return UUID(x_organization_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "X-Organization-ID must be a UUID") from exc


Org = Annotated[UUID, Depends(organization)]
Ctx = Annotated[LlmContext, Depends(ctx)]


# ---------------------------------------------------------------------------------- models
class ProviderStatus(BaseModel):
    name: str
    status: str
    error: str | None = None
    model_count: int = 0


class ModelsResponse(BaseModel):
    data: list[ModelInfo]
    providers: list[ProviderStatus]


def build_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["models"])

    @router.get("/models", response_model=ModelsResponse)
    async def list_models(org: Org, c: Ctx) -> ModelsResponse:
        providers = await c.registry.all(org)

        async def one(p: Any) -> list[ModelInfo] | ProviderError:
            if isinstance(p, ProviderError):
                return p
            try:
                return await asyncio.wait_for(p.list_models(), timeout=10)
            except TimeoutError:
                return ProviderError("timeout")
            except ProviderError as exc:
                return exc

        results = await asyncio.gather(*(one(p) for _, p in providers))
        data: list[ModelInfo] = []
        statuses: list[ProviderStatus] = []
        for (name, _), res in zip(providers, results, strict=True):
            if isinstance(res, ProviderError):
                statuses.append(ProviderStatus(name=name, status="down", error=res.code))
            else:
                data.extend(res)
                statuses.append(ProviderStatus(name=name, status="up", model_count=len(res)))
        return ModelsResponse(data=data, providers=statuses)

    @router.post("/chat/completions", response_model=None)
    async def chat(body: ChatRequest, org: Org, c: Ctx) -> Response:
        cid = correlation_id_var.get()
        if body.stream:
            return StreamingResponse(
                c.service.stream(org, body, cid),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
        try:
            return JSONResponse(await c.service.complete(org, body, cid))
        except ProviderError as exc:
            return provider_problem(exc)

    @router.post("/embeddings", response_model=None)
    async def embeddings(body: EmbeddingRequest, org: Org, c: Ctx) -> Response:
        try:
            return JSONResponse(await c.service.embed(org, body, correlation_id_var.get()))
        except ProviderError as exc:
            return provider_problem(exc)

    # ------------------------------------------------------------------------------ providers
    class PriceIn(BaseModel):
        input: float = Field(ge=0, le=10_000)
        output: float = Field(ge=0, le=10_000)

    class ProviderIn(BaseModel):
        name: str
        kind: ProviderKind = "openai_compatible"
        base_url: str = Field(max_length=500)
        api_key: str | None = Field(default=None, min_length=1, max_length=1000)
        pricing: dict[str, PriceIn] = Field(default_factory=dict, max_length=500)

        @field_validator("name")
        @classmethod
        def _name(cls, v: str) -> str:
            if not NAME_RE.match(v):
                raise ValueError("name must be 2-40 chars: lowercase letters, digits and hyphens")
            if v == BUILTIN_OLLAMA:
                raise ValueError("'ollama' is reserved for the built-in local provider")
            return v

    class ProviderPatch(BaseModel):
        """Edit a provider in place. The name (bound into the API key's encryption) and kind cannot change."""

        base_url: str | None = Field(default=None, max_length=500)
        enabled: bool | None = None
        api_key: str | None = Field(default=None, min_length=1, max_length=1000)
        clear_api_key: bool = False
        pricing: dict[str, PriceIn] | None = Field(default=None, max_length=500)

    def provider_out(r: ProviderRecord) -> dict[str, Any]:
        return {
            "id": str(r.id),
            "name": r.name,
            "kind": r.kind,
            "base_url": r.base_url,
            "enabled": r.enabled,
            "has_api_key": r.api_key_ciphertext is not None,
            "api_key_hint": r.api_key_hint,
            "pricing": r.pricing,
            "source": "user",
            "created_at": r.created_at.isoformat(),
        }

    @router.get("/providers")
    async def list_providers(org: Org, c: Ctx) -> dict[str, Any]:
        builtin: dict[str, Any] = {
            "id": None,
            "name": BUILTIN_OLLAMA,
            "kind": "ollama",
            "base_url": c.registry.builtin.base_url,
            "enabled": True,
            "has_api_key": False,
            "api_key_hint": None,
            "pricing": {},
            "source": "builtin",
            "created_at": None,
        }
        return {"data": [builtin, *(provider_out(r) for r in await c.registry.records(org))]}

    @router.post("/providers", status_code=201, response_model=None)
    async def create_provider(body: ProviderIn, org: Org, c: Ctx) -> Response:
        if c.store is None:
            return problem(
                503, "Storage unavailable", "Provider storage is not configured.", "storage_unavailable"
            )
        try:
            await validate_provider_url(body.base_url, c.allow_private_urls, c.registry.resolver)
        except UnsafeProviderUrl as exc:
            return problem(400, "Provider URL not allowed", str(exc), "unsafe_provider_url")
        ciphertext = nonce = hint = None
        if body.api_key:
            try:
                enc = c.box.encrypt(body.api_key, org, body.name)
            except SecretsUnavailable:
                return problem(
                    503,
                    "Secret storage unavailable",
                    "Set RAGZ_SECRETS_KEY on the ai-engine to store API keys.",
                    "secrets_unavailable",
                )
            ciphertext, nonce, hint = enc.ciphertext, enc.nonce, enc.hint
        try:
            rec = await c.store.create(
                org,
                name=body.name,
                kind=body.kind,
                base_url=body.base_url.rstrip("/"),
                ciphertext=ciphertext,
                nonce=nonce,
                hint=hint,
                pricing={k: v.model_dump() for k, v in body.pricing.items()},
            )
        except DuplicateProvider:
            return problem(
                409, "Provider exists", f"A provider named '{body.name}' already exists.", "duplicate"
            )
        return JSONResponse(provider_out(rec), status_code=201)

    @router.patch("/providers/{provider_id}", response_model=None)
    async def update_provider(provider_id: UUID, body: ProviderPatch, org: Org, c: Ctx) -> Response:
        current = (
            next((r for r in await c.registry.records(org) if r.id == provider_id), None) if c.store else None
        )
        if c.store is None or current is None:
            return problem(404, "Not found", "No such provider.", "not_found")
        if body.api_key and body.clear_api_key:
            return problem(
                400, "Invalid request", "Set a new API key or clear it, not both.", "invalid_request"
            )
        fields: dict[str, Any] = {}
        if body.base_url is not None:
            try:
                await validate_provider_url(body.base_url, c.allow_private_urls, c.registry.resolver)
            except UnsafeProviderUrl as exc:
                return problem(400, "Provider URL not allowed", str(exc), "unsafe_provider_url")
            fields["base_url"] = body.base_url.rstrip("/")
        if body.enabled is not None:
            fields["enabled"] = body.enabled
        if body.pricing is not None:
            fields["pricing"] = {k: v.model_dump() for k, v in body.pricing.items()}
        if body.api_key:
            try:
                enc = c.box.encrypt(body.api_key, org, current.name)
            except SecretsUnavailable:
                return problem(
                    503,
                    "Secret storage unavailable",
                    "Set RAGZ_SECRETS_KEY on the ai-engine to store API keys.",
                    "secrets_unavailable",
                )
            fields |= {
                "api_key_ciphertext": enc.ciphertext,
                "api_key_nonce": enc.nonce,
                "api_key_hint": enc.hint,
            }
        elif body.clear_api_key:
            fields |= {"api_key_ciphertext": None, "api_key_nonce": None, "api_key_hint": None}
        if not fields:
            return JSONResponse(provider_out(current))
        rec = await c.store.update(org, provider_id, fields)
        if rec is None:
            return problem(404, "Not found", "No such provider.", "not_found")
        return JSONResponse(provider_out(rec))

    @router.delete("/providers/{provider_id}", status_code=204, response_model=None)
    async def delete_provider(provider_id: UUID, org: Org, c: Ctx) -> Response:
        if c.store is None or not await c.store.delete(org, provider_id):
            return problem(404, "Not found", "No such provider.", "not_found")
        return Response(status_code=204)

    # ------------------------------------------------------------------------------ usage
    @router.get("/usage/summary")
    async def usage_summary(
        org: Org, c: Ctx, days: Annotated[int, Query(ge=1, le=366)] = 30
    ) -> dict[str, Any]:
        rows = await c.service.usage.summary(org, days)
        items = [{**r, "cost_usd": float(r["cost_usd"]) if r["cost_usd"] is not None else None} for r in rows]
        totals = {
            "requests": sum(r["requests"] for r in rows),
            "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
            "completion_tokens": sum(r["completion_tokens"] for r in rows),
            "cost_usd": float(sum((r["cost_usd"] for r in rows if r["cost_usd"] is not None), start=0)),
            "cost_incomplete": any(r["cost_incomplete"] for r in rows),
            "tokens_estimated": any(r["tokens_estimated"] for r in rows),
        }
        return {"days": days, "data": items, "totals": totals}

    return router
