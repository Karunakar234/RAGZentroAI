# services/ai-engine

Python 3.12+ · FastAPI · Pydantic. Hosts AI processing for RAGZentro AI. v0.1 provides the service foundation; the model gateway (v0.2), ingestion (v0.3) and RAG strategies (v0.4+) are built here as modules.

## Run
```bash
uv sync                                              # install from uv.lock
cp ../../.env.example ../../.env                     # optional; settings use the RAGZ_ prefix
uv run uvicorn ai_engine.main:app --reload --port 8001
```
- `GET /health/live`: process liveness (no dependency calls)
- `GET /health/ready`: PostgreSQL + pgvector (**required**) and Ollama (**optional**). The overall status is `up`, `degraded` (optional dependency down, HTTP 200) or `down` (HTTP 503)
- `GET /v1/system/info`: requires `X-Internal-Token` when `RAGZ_INTERNAL_API_TOKEN` is set (always required in production)
- `GET /docs`: OpenAPI UI (disabled when `RAGZ_ENVIRONMENT=production`)

## Quality gates
```bash
uv run pytest --cov                                   # unit tests
RAGZ_TEST_DATABASE_URL=postgresql://... uv run pytest # + integration tests against real Postgres/pgvector
uv run ruff check . && uv run ruff format --check .
uv run mypy                                           # strict
```
