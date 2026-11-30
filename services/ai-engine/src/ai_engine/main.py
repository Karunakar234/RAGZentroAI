"""FastAPI application factory.

Run locally:  uv run uvicorn ai_engine.main:app --reload --port 8001
"""

import hmac
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ai_engine import __version__
from ai_engine.agents.api import AgentContext, build_agent_router
from ai_engine.agents.orchestration_api import build_orchestration_router
from ai_engine.agents.orchestration_store import OrchestrationStore
from ai_engine.agents.orchestrator import OrchestratorService
from ai_engine.agents.runner import AgentService
from ai_engine.agents.store import AgentStore
from ai_engine.agents.tools import Tool
from ai_engine.config import Settings, get_settings
from ai_engine.connectors.api import ConnectorContext, build_connector_router
from ai_engine.connectors.folder import parse_roots
from ai_engine.connectors.store import ConnectorStore
from ai_engine.connectors.sync import SyncService
from ai_engine.corrective.web import SearxngSearch
from ai_engine.data.api import DataContext, build_data_router
from ai_engine.data.store import DataStore
from ai_engine.db import Database
from ai_engine.evaluation.api import EvalContext, build_evaluation_router
from ai_engine.evaluation.runner import EvalDeps, EvalWorker, ExperimentRunner
from ai_engine.evaluation.store import EvalStore
from ai_engine.graph.api import GraphContext, build_graph_router
from ai_engine.graph.communities import CommunityBuilder
from ai_engine.graph.extract import Extractor
from ai_engine.graph.neo4j import GraphMirror, Neo4jError, Neo4jGraph
from ai_engine.graph.retrieve import GraphRetriever
from ai_engine.graph.store import GraphStore
from ai_engine.health import CheckResult, HealthCheck, database_check, ollama_check, run_checks
from ai_engine.ingestion.api import IngestionContext, build_ingestion_router
from ai_engine.ingestion.storage import LocalObjectStore
from ai_engine.ingestion.store import IngestionStore
from ai_engine.ingestion.worker import IngestionWorker
from ai_engine.llm.api import LlmContext, build_router
from ai_engine.llm.registry import ProviderRegistry
from ai_engine.llm.secrets import SecretBox
from ai_engine.llm.service import ModelService
from ai_engine.llm.stores import PgProviderStore, PgUsageSink, ProviderStore, UsageSink
from ai_engine.llm.url_guard import Resolver, system_resolver
from ai_engine.mcp.api import McpContext, build_mcp_admin_router
from ai_engine.mcp.server import build_mcp_router
from ai_engine.mcp.service import McpService, parse_stdio_servers
from ai_engine.mcp.store import McpStore
from ai_engine.memory.api import MemoryContext, build_memory_router
from ai_engine.memory.service import MemoryService
from ai_engine.memory.store import MemoryStore
from ai_engine.observability import CorrelationIdMiddleware, configure_logging
from ai_engine.prompts.api import build_prompt_router
from ai_engine.prompts.store import PromptStore
from ai_engine.rag.api import RagContext, build_rag_router
from ai_engine.rag.service import RagService
from ai_engine.rag.store import ConversationStore
from ai_engine.retrieval.retriever import Retriever
from ai_engine.retrieval.store import RetrievalStore
from ai_engine.workflows.api import WorkflowContext, build_workflow_router, fire_schedule
from ai_engine.workflows.engine import Deps, WorkflowEngine, WorkflowWorker
from ai_engine.workflows.store import WorkflowStore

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


def create_app(
    settings: Settings | None = None,
    checks: list[HealthCheck] | None = None,
    *,
    provider_store: ProviderStore | None = None,
    usage_sink: UsageSink | None = None,
    http_client: httpx.AsyncClient | None = None,
    resolver: Resolver = system_resolver,
    agent_tools: Callable[[], list[Tool]] | None = None,
) -> FastAPI:
    """Build the app. Tests inject fakes; production wires PostgreSQL-backed stores. `agent_tools` adds
    extra agent tools (tests only today); side-effecting ones still require a human approval."""
    settings = settings or get_settings()
    settings.validate_for_runtime()
    configure_logging(settings.log_level)
    allow_private = settings.private_provider_urls_allowed

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            health_client = await stack.enter_async_context(
                httpx.AsyncClient(timeout=settings.health_check_timeout_seconds)
            )
            llm_client: httpx.AsyncClient
            if http_client is not None:
                llm_client = http_client
            else:
                llm_client = await stack.enter_async_context(
                    httpx.AsyncClient(
                        timeout=httpx.Timeout(
                            settings.llm_read_timeout_seconds, connect=settings.llm_connect_timeout_seconds
                        ),
                        follow_redirects=False,  # a redirect could bypass the SSRF checks
                    )
                )
            store, sink = provider_store, usage_sink
            db: Database | None = None
            if store is None or sink is None:
                db = Database(settings.database_url.get_secret_value(), settings.database_pool_max_size)
                await db.open()
                stack.push_async_callback(db.close)
                store = store or PgProviderStore(db)
                sink = sink or PgUsageSink(db)
            box = SecretBox(settings.secrets_key_bytes())
            registry = ProviderRegistry(
                store=store,
                client=llm_client,
                box=box,
                ollama_base_url=settings.ollama_base_url,
                allow_private_urls=allow_private,
                cache_seconds=settings.model_list_cache_seconds,
                resolver=resolver,
            )
            app.state.llm = LlmContext(
                registry=registry,
                service=ModelService(registry, sink, settings.llm_first_token_timeout_seconds),
                store=store,
                box=box,
                allow_private_urls=allow_private,
            )
            # Ingestion needs the real database (it is disabled when tests inject in-memory stores).
            app.state.ingestion = None
            app.state.rag = None
            app.state.agents = None
            app.state.graph = None
            app.state.data = None
            app.state.mcp = None
            app.state.connectors = None
            app.state.memory = None
            app.state.evaluation = None
            if db is not None:
                ingestion_store = IngestionStore(db)
                graph_store = GraphStore(db)
                neo4j, mirror = None, None
                if settings.neo4j_url:
                    neo4j = Neo4jGraph(
                        settings.neo4j_url,
                        settings.neo4j_user,
                        settings.neo4j_password.get_secret_value() if settings.neo4j_password else "",
                        settings.neo4j_database,
                        # its own client: an operator-configured service, not a model provider
                        await stack.enter_async_context(httpx.AsyncClient(timeout=10)),
                    )
                    mirror = GraphMirror(graph_store, neo4j)
                    try:
                        await neo4j.setup()
                    except Neo4jError:
                        log.warning(
                            "neo4j unavailable at startup; graph traversal uses PostgreSQL until it is"
                        )
                retriever = Retriever(
                    RetrievalStore(db), app.state.llm.service, GraphRetriever(graph_store, neo4j)
                )
                worker = IngestionWorker(
                    ingestion_store,
                    objects := LocalObjectStore(Path(settings.storage_dir)),
                    app.state.llm.service,
                    concurrency=settings.ingestion_workers,
                    poll_seconds=settings.ingestion_poll_seconds,
                    stale_seconds=settings.ingestion_stale_seconds,
                    backoff_seconds=settings.ingestion_backoff_seconds,
                    extraction_timeout=settings.extraction_timeout_seconds,
                    batch_size=settings.embed_batch_size,
                    extractor=Extractor(app.state.llm.service, settings.graph_extraction_concurrency),
                    graph_max_chunks=settings.graph_max_chunks,
                    mirror=mirror,
                )
                app.state.ingestion = IngestionContext(
                    store=ingestion_store,
                    objects=objects,
                    models=app.state.llm.service,
                    worker=worker,
                    retriever=retriever,
                    max_upload_bytes=settings.max_upload_mb * 1_048_576,
                    max_attempts=settings.ingestion_max_attempts,
                    mirror=mirror,
                )
                data_store = DataStore(db)
                app.state.data = DataContext(
                    store=data_store,
                    ingestion=ingestion_store,
                    models=app.state.llm.service,
                    box=box,
                    platform_dsn=settings.database_url.get_secret_value(),
                    allow_private=allow_private,
                    resolver=resolver,
                )
                mcp_store = McpStore(db)
                mcp_service = McpService(
                    mcp_store,
                    box,
                    llm_client,
                    resolver,
                    allow_private,
                    parse_stdio_servers(settings.mcp_stdio_servers),
                    timeout=settings.mcp_tool_timeout_seconds,
                    max_tools=settings.mcp_max_tools_per_run,
                )
                app.state.mcp = McpContext(mcp_store, mcp_service)
                connector_store = ConnectorStore(db)
                # tests inject one client for every outbound call; otherwise connectors get their own
                connector_client: httpx.AsyncClient = (
                    http_client
                    if http_client is not None
                    else await stack.enter_async_context(httpx.AsyncClient(timeout=30))
                )
                sync_service = SyncService(
                    connector_store,
                    app.state.ingestion,
                    box,
                    connector_client,
                    resolver,
                    allow_private,
                    folder_roots=parse_roots(settings.connector_folder_roots),
                    github_api_url=settings.github_api_url,
                    max_items=settings.connector_max_items,
                    max_item_bytes=settings.connector_max_item_mb * 1_048_576,
                )
                stack.push_async_callback(sync_service.stop)
                app.state.connectors = ConnectorContext(connector_store, sync_service, ingestion_store)
                memory_store = MemoryStore(db)
                memory_service = MemoryService(
                    memory_store,
                    app.state.llm.service,
                    retention_days=settings.memory_retention_days,
                    recall_k=settings.memory_recall_k,
                    recall_chars=settings.memory_recall_chars,
                )
                app.state.memory = MemoryContext(memory_store, memory_service)
                conversations = ConversationStore(db)
                web = (
                    SearxngSearch(settings.web_search_url, llm_client, resolver, allow_private)
                    if settings.web_search_url
                    else None
                )
                app.state.rag = RagContext(
                    service=RagService(
                        retriever,
                        conversations,
                        app.state.llm.service,
                        web=web,
                        graph=graph_store,
                        data=data_store,
                        memory=memory_service,
                    ),
                    conversations=conversations,
                    ingestion=ingestion_store,
                )
                app.state.graph_neo4j = neo4j  # tests inspect the mirror
                app.state.graph = GraphContext(
                    graph_store, CommunityBuilder(graph_store, app.state.llm.service), ingestion_store
                )
                app.state.prompts = PromptStore(db)
                agent_store = AgentStore(db)
                agent_service = AgentService(
                    agent_store,
                    ingestion_store,
                    retriever,
                    app.state.llm.service,
                    web=web,
                    extra_tools=agent_tools,
                    data=data_store,
                    mcp=mcp_service,
                    memory=memory_service,
                )
                orchestrator = OrchestratorService(OrchestrationStore(db), agent_service)
                app.state.agents = AgentContext(
                    service=agent_service,
                    store=agent_store,
                    ingestion=ingestion_store,
                    web_available=web is not None,
                    orchestrator=orchestrator,
                )
                workflow_store = WorkflowStore(db)
                engine = WorkflowEngine(
                    Deps(
                        workflow_store,
                        ingestion_store,
                        retriever,
                        app.state.rag.service,
                        agent_service,
                        orchestrator,
                        data_store,
                        app.state.llm.service,
                        mcp_service,
                        app.state.prompts,
                    )
                )
                wf = WorkflowContext(workflow_store, engine, None, box, ingestion_store)

                async def fire(org: Any, trigger_id: Any) -> None:
                    await fire_schedule(wf, org, trigger_id)

                wf.worker = WorkflowWorker(
                    engine,
                    workflow_store,
                    fire,
                    settings.workflow_workers,
                    stale_seconds=settings.workflow_stale_seconds,
                )
                app.state.workflows = wf
                if settings.workflow_workers > 0:
                    await wf.worker.start()
                    stack.push_async_callback(wf.worker.stop)
                eval_store = EvalStore(db)
                runner = ExperimentRunner(
                    EvalDeps(
                        eval_store,
                        ingestion_store,
                        app.state.rag.service,
                        app.state.llm.service,
                        app.state.prompts,
                        workflow_store,
                        engine,
                    )
                )
                ev = EvalContext(
                    eval_store,
                    runner,
                    None,
                    ingestion_store,
                    app.state.rag.service.conversations,
                    workflow_store,
                )
                ev.worker = EvalWorker(
                    runner, eval_store, settings.eval_workers, stale_seconds=settings.eval_stale_seconds
                )
                app.state.evaluation = ev
                if settings.eval_workers > 0:
                    await ev.worker.start()
                    stack.push_async_callback(ev.worker.stop)
                if settings.ingestion_workers > 0:
                    await worker.start()
                    stack.push_async_callback(worker.stop)
            app.state.checks = (
                checks
                if checks is not None
                else [database_check(settings), ollama_check(settings, health_client)]
            )
            log.info("ai-engine started")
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

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Report which fields are wrong, but never echo submitted values (they may hold secrets).
        errors = [{"loc": list(e.get("loc", [])), "msg": e.get("msg", "")} for e in exc.errors()]
        return JSONResponse(
            {
                "type": "about:blank",
                "title": "Invalid request",
                "status": 422,
                "detail": "The request body is invalid.",
                "code": "validation_error",
                "errors": errors,
            },
            status_code=422,
            media_type="application/problem+json",
        )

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

    app.include_router(build_router(require_internal_token))
    app.include_router(build_ingestion_router(require_internal_token))
    app.include_router(build_rag_router(require_internal_token))
    app.include_router(build_agent_router(require_internal_token))
    app.include_router(build_orchestration_router(require_internal_token))
    app.include_router(build_prompt_router(require_internal_token))
    app.include_router(build_workflow_router(require_internal_token))
    app.include_router(build_evaluation_router(require_internal_token))
    app.include_router(build_graph_router(require_internal_token))
    app.include_router(build_data_router(require_internal_token))
    app.include_router(build_mcp_admin_router(require_internal_token))
    app.include_router(build_mcp_router(require_internal_token))
    app.include_router(build_connector_router(require_internal_token))
    app.include_router(build_memory_router(require_internal_token))
    return app


app = create_app()
