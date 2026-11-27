"""FastAPI application factory.

Run locally:  uv run uvicorn ai_engine.main:app --reload --port 8001
"""

import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ai_engine import __version__
from ai_engine.config import Settings, get_settings
from ai_engine.health import CheckResult, HealthCheck, database_check, ollama_check, run_checks
from ai_engine.observability import CorrelationIdMiddleware, configure_logging

log = logging.getLogger("ai_engine")


class ComponentStatus(BaseModel):
    name: str
    status: Literal["up", "down"]
    required: bool
    latency_ms: float
    details: dict[str, str | int | bool]


class HealthResponse(BaseModel):
    service: str = "ai-engine"
    version: str = __version__
    status: Literal["up", "degraded", "down"]
    components: list[ComponentStatus] = []


def _to_component(r: CheckResult) -> ComponentStatus:
    return ComponentStatus(
        name=r.name, status=r.status, required=r.required, latency_ms=r.latency_ms, details=r.details
    )


def create_app(settings: Settings | None = None, checks: list[HealthCheck] | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.validate_for_runtime()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with httpx.AsyncClient(timeout=settings.health_check_timeout_seconds) as client:
            app.state.checks = (
                checks if checks is not None else [database_check(settings), ollama_check(settings, client)]
            )
            log.info("ai-engine started", extra={})
            yield

    is_prod = settings.environment == "production"
    app = FastAPI(
        title="RAGZentro AI — AI Engine",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if is_prod else "/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/openapi.json",
    )
    app.add_middleware(CorrelationIdMiddleware)

    def require_internal_token(x_internal_token: Annotated[str | None, Header()] = None) -> None:
        """Service-to-service auth. In development without a configured token, calls are allowed."""
        expected = settings.internal_api_token
        if expected is None:
            return
        if not x_internal_token or not hmac.compare_digest(x_internal_token, expected.get_secret_value()):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid internal token")

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")  # full detail in logs; generic message to callers
        return JSONResponse({"detail": "internal server error"}, status_code=500)

    @app.get("/health/live", response_model=HealthResponse, tags=["health"])
    async def live() -> HealthResponse:
        return HealthResponse(status="up")

    @app.get(
        "/health/ready",
        response_model=HealthResponse,
        tags=["health"],
        responses={503: {"model": HealthResponse}},
    )
    async def ready(request: Request) -> JSONResponse:
        overall, results = await run_checks(request.app.state.checks)
        body = HealthResponse(status=overall, components=[_to_component(r) for r in results])
        code = status.HTTP_503_SERVICE_UNAVAILABLE if overall == "down" else status.HTTP_200_OK
        return JSONResponse(body.model_dump(), status_code=code)

    @app.get("/v1/system/info", tags=["system"], dependencies=[Depends(require_internal_token)])
    async def info() -> dict[str, str]:
        return {"service": "ai-engine", "version": __version__, "environment": settings.environment}

    return app


app = create_app()
