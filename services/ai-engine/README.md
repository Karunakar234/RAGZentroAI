# services/ai-engine

Python 3.12+ · FastAPI · Pydantic · psycopg 3. Internal AI service: the **universal model gateway** (v0.2), with ingestion and RAG strategies to follow. It is called only by the api-gateway (`X-Internal-Token`, `X-Organization-ID`).

## Run
```bash
uv sync
export RAGZ_DATABASE_URL=postgresql://ragz_app:<password>@localhost:5432/ragzentro   # never a superuser
export RAGZ_SECRETS_KEY=$(python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())")
uv run uvicorn ai_engine.main:app --reload --port 8001
```

## API (internal)
| Route | Purpose |
|---|---|
| `GET /health/live`, `/health/ready` | Liveness; readiness (DB + pgvector + `rls_enforced` **required**, Ollama optional) |
| `GET /v1/models` | Models from every provider with capabilities; per-provider status |
| `POST /v1/chat/completions` | `{"model":"ollama/qwen3:8b","messages":[…],"stream":true,"fallback_models":["groq/…"]}` → JSON or SSE (`start`, `delta`, `done`, `error`) |
| `POST /v1/embeddings` | `{"model":"ollama/nomic-embed-text","input":["…"]}` |
| `GET/POST /v1/providers`, `DELETE /v1/providers/{id}` | OpenAI-compatible providers; API keys encrypted, never returned |
| `GET /v1/usage/summary?days=30` | Tokens, cost, errors, latency per model |

## Code map
`llm/types.py` (requests, limits) · `llm/providers/` (adapters) · `llm/registry.py` (provider resolution, key decryption, SSRF re-check) · `llm/service.py` (routing, fallback, SSE, accounting) · `llm/secrets.py` · `llm/url_guard.py` · `llm/stores.py` (Postgres, tenant-scoped) · `db.py` (pool + `tenant()` RLS context).

## Quality gates
```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy
RAGZ_TEST_DATABASE_URL=postgresql://ragz_app:…/ragz_test RAGZ_TEST_ADMIN_DATABASE_URL=postgresql://postgres:…/ragz_test uv run pytest --cov
RAGZ_TEST_OLLAMA_URL=http://localhost:11434 RAGZ_TEST_CHAT_MODEL=qwen3:0.6b RAGZ_TEST_EMBED_MODEL=all-minilm uv run pytest -m ollama
```
