# RAGZentro AI

**One Platform. Unlimited AI Intelligence.**

RAGZentro AI is an open-source, local-first platform for retrieval-augmented generation (RAG) and agentic AI. It is being built as shared AI infrastructure (models, knowledge bases, agents, memory, workflows) that other applications such as ApplyZentro can use through APIs, instead of each app rebuilding its own AI stack.

[![CI](https://github.com/Karunakar234/RAGZentroAI/actions/workflows/ci.yml/badge.svg)](https://github.com/Karunakar234/RAGZentroAI/actions/workflows/ci.yml)

> **Status: v0.8.0 — Agentic RAG (verified).** Ask questions about your documents in the AI Chat, or give a task to the research agent on the Agent Runs page:
> - The agent searches and reads your documents step by step with read-only tools, within hard budgets (steps, model calls, tokens, cost, time), and every step is saved.
> - Repeated calls are refused, and any future action with side effects waits for a person's approval.
> - Answers cite their passages, say so when the documents don't cover a question, and each cited statement is checked against its sources.
> - Chat grades retrieved passages, retries with a rewritten query when evidence is missing, splits multi-part questions and can search several knowledge bases.
> - Web search can fill gaps if you enable it, and is always labelled.
>
> GraphRAG arrives in v0.9. See [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) and [ROADMAP.md](ROADMAP.md).

## Architecture at a glance
```
Browser ──► apps/web (Next.js 16) ──► services/api-gateway (Spring Boot 4.1, Java 21) ──► services/ai-engine (FastAPI)
                 BFF /api/*                auth · tenancy · public REST API                 RAG · agents · model gateway
                                                     │                                              │
                                                     └──────────► PostgreSQL 16 + pgvector ◄─────────┘
                                                                                        Ollama (local LLMs, optional)
```
Details: [ARCHITECTURE.md](ARCHITECTURE.md) · Decisions: [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md)

## Quick start (Docker)
Requirements: Docker Desktop (Windows/macOS) or Docker Engine + Compose (Linux), 8 GB RAM. Ollama (on your machine or via `--profile ollama`) gives you free local chat and embedding models.

```bash
git clone https://github.com/Karunakar234/RAGZentroAI.git
cd RAGZentroAI
cp .env.example .env
# edit .env: set POSTGRES_PASSWORD, RAGZ_DB_APP_PASSWORD, RAGZ_API_KEY (32+ chars) and RAGZ_SECRETS_KEY
#   (the comments in .env.example show one-line commands that generate each value)
docker compose up --build     # add --profile ollama to also run Ollama in Docker
```
Open http://localhost:3000. The **System status** card shows every service.
- **Playground**: pick a model and chat (install a local model first: `ollama pull qwen3:8b`).
- **Models & Providers**: add OpenAI, Groq, OpenRouter… with your own key (encrypted at rest).
- **Cost & Tokens**: usage per model.
- **AI Chat**: pick a knowledge base and ask questions; answers cite their sources like [S1].
- **Knowledge Bases**: create one with an embedding model (for example `ollama pull nomic-embed-text`), open it, drop in documents, and inspect chunks or try a search.
- API docs: http://localhost:8080/swagger-ui.html. API calls need `Authorization: Bearer <RAGZ_API_KEY>`.

```bash
curl -N http://localhost:8080/api/v1/chat/completions -H "Authorization: Bearer $RAGZ_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"ollama/qwen3:8b","stream":true,"messages":[{"role":"user","content":"Hello!"}]}'

# Upload a document (raw bytes) into a knowledge base, then search it
curl http://localhost:8080/api/v1/knowledge-bases/$KB/documents?filename=guide.pdf -H "Authorization: Bearer $RAGZ_API_KEY" \
  -H "Content-Type: application/octet-stream" --data-binary @guide.pdf
curl http://localhost:8080/api/v1/knowledge-bases/$KB/search -H "Authorization: Bearer $RAGZ_API_KEY" \
  -H "Content-Type: application/json" -d '{"query":"refund policy","k":5,"strategy":"hybrid","filters":{"heading":"billing"}}'

# Ask a question (Server-Sent Events; add "conversation_id" for follow-ups, "stream": false for JSON)
curl -N http://localhost:8080/api/v1/knowledge-bases/$KB/chat -H "Authorization: Bearer $RAGZ_API_KEY" \
  -H "Content-Type: application/json" -d '{"message":"What is the refund policy?","model":"ollama/qwen3:8b"}'

# Give the research agent a task with budgets (SSE: run, step, approval, answer, done), then read its history
curl -N http://localhost:8080/api/v1/knowledge-bases/$KB/agent-runs -H "Authorization: Bearer $RAGZ_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"question":"Compare the refund and shipping policies","model":"ollama/qwen3:8b","budgets":{"max_steps":6,"max_seconds":120}}'
curl http://localhost:8080/api/v1/agent-runs/$RUN -H "Authorization: Bearer $RAGZ_API_KEY"
```

## Quick start (without Docker)
| Component | Command |
|---|---|
| Database | PostgreSQL 16 with the `vector` extension, then `scripts/validate-migrations.sh` |
| api-gateway | `cd services/api-gateway && mvn spring-boot:run` (Java 21, Maven 3.9) |
| ai-engine | `cd services/ai-engine && uv sync && uv run uvicorn ai_engine.main:app --port 8001` |
| web | `cd apps/web && npm ci && npm run dev` (Node 22) |

## Repository layout
| Path | Contents |
|---|---|
| `apps/web` | Next.js workspace UI (Midnight Liquid Glass) |
| `services/api-gateway` | Spring Boot: public API, security, Flyway migrations |
| `services/ai-engine` | FastAPI: AI processing: model gateway (`llm/`), document ingestion (`ingestion/`), RAG chat (`rag/`); more RAG strategies and agents as they land |
| `database/migrations` | The single source of truth for the schema (Flyway `V<n>__*.sql`) |
| `tutorials/` | 12 runnable learning apps (Ollama) that explain the core techniques |
| `packages/*`, other `services/*` | Planned modules; each README states its target milestone |
| `scripts/` | Developer and CI helper scripts |

## Hardware and costs (honest numbers)
- **v0.1 stack** (no LLM): about 1.5 GB RAM total. Measured: ai-engine ≈ 82 MB RSS. The gateway JVM and Postgres were not measured yet.
- **Local LLMs via Ollama**: `qwen3:8b` needs about 8 GB of free RAM/VRAM, and `qwen3:4b` about 4–5 GB. Small local models are less accurate than frontier cloud models.
- **Cost**: the whole core runs on free, open-source software. Cloud model providers (from v0.2) are optional and bill you directly; free tiers are limited and can change.

## Contributing & security
[CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md)

Inspired by the open-source [awesome-llm-apps](https://github.com/Shubhamsaboo/awesome-llm-apps) collection (Apache-2.0). RAGZentro AI is an original implementation, not a copy. Licensed under Apache-2.0.
