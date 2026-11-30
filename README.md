# RAGZentro AI

**One Platform. Unlimited AI Intelligence.**

RAGZentro AI is an open-source, local-first platform for retrieval-augmented generation (RAG) and agentic AI. It is being built as shared AI infrastructure (models, knowledge bases, agents, memory, workflows) that other applications such as ApplyZentro can use through APIs, instead of each app rebuilding its own AI stack.

[![CI](https://github.com/Karunakar234/RAGZentroAI/actions/workflows/ci.yml/badge.svg)](https://github.com/Karunakar234/RAGZentroAI/actions/workflows/ci.yml)

> **Status: v0.17.0 — Evaluation & optimization studio (verified).** Ask questions about your documents and tables in the AI Chat, give tasks to the research agent, or explore the knowledge graph:
> - Keep a knowledge base in sync with web pages, a GitHub repository or a shared folder; connect MCP servers so the agent can use their tools (each tool asks for your approval until you mark it read-only); other apps can use RAGZentro as an MCP server.
> - Spreadsheets (CSV, XLSX) and read-only PostgreSQL snapshots become tables that chat and agents query with SQL, in a sandbox that only sees the tables and columns you allow; answers cite the query result with its SQL.
> - Scanned PDFs and images (PNG, JPEG, and pictures inside PDF and DOCX files) are read by OCR; tables become structured rows; a vision model can describe images (labelled as generated, never presented as document text).
> - With a graph model set, indexing extracts entities and the facts linking them, and graph retrieval follows those facts across documents.
> - The research agent searches and reads your documents step by step within hard budgets, with every step saved.
> - Answers cite their passages (and show the image or scan behind them), say so when the documents don't cover a question, and each cited statement is checked against its sources.
>
> - The assistant remembers what you tell it about yourself (never what documents say), shows which memories it used, and lets you edit, export, pause or delete them.
>
> - A team of specialist agents (researcher, data analyst, tool operator) works on multi-part tasks under shared budgets: review or edit the plan first, approve every side effect, and see which agent found each citation in the Execution History.
>
> - Every module is one keystroke away (Ctrl/Cmd+K), on desktop and phone; reusable prompt templates; API keys, a Developer Portal and TypeScript/Python SDKs (`sdks/`) for other apps.
>
> - Workflows: chain retrieval, answers, agents, SQL, tools, conditions and approvals on a canvas; publish immutable versions; run them in the background, on a schedule or from a signed webhook; start from 4 templates.
>
> - Evaluation Studio: measure retrieval and answers on your own questions (Recall@K, MRR, NDCG, faithfulness and more), compare up to four configurations with significance tests, promote the winner after approval (with rollback) and run regression gates on a schedule or from CI.
>
> Enterprise security hardening (OIDC/JWT, roles, audit, PII redaction, rate limits) arrives in v0.18. See [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) and [ROADMAP.md](ROADMAP.md).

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

# Upload a scan or a photo (OCR), and describe images with a vision model
curl http://localhost:8080/api/v1/knowledge-bases/$KB/documents?filename=receipt.png -H "Authorization: Bearer $RAGZ_API_KEY" \
  -H "Content-Type: application/octet-stream" --data-binary @receipt.png
curl -X PATCH http://localhost:8080/api/v1/knowledge-bases/$KB -H "Authorization: Bearer $RAGZ_API_KEY" \
  -H "Content-Type: application/json" -d '{"vision_model":"ollama/moondream"}'

# Turn on the knowledge graph (re-indexes), then search across facts and browse entities
curl -X PATCH http://localhost:8080/api/v1/knowledge-bases/$KB -H "Authorization: Bearer $RAGZ_API_KEY" \
  -H "Content-Type: application/json" -d '{"graph_model":"ollama/qwen3:8b"}'
curl http://localhost:8080/api/v1/knowledge-bases/$KB/search -H "Authorization: Bearer $RAGZ_API_KEY" \
  -H "Content-Type: application/json" -d '{"query":"Who manages the team that owns Project Falcon?","strategy":"graph"}'
curl "http://localhost:8080/api/v1/knowledge-bases/$KB/graph/entities?q=falcon" -H "Authorization: Bearer $RAGZ_API_KEY"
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
