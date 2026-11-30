# Architecture

## Principles
1. **Local-first, free-first.** The full core runs on open-source software and local models. Paid providers are optional adapters.
2. **Modular monolith before microservices.** Logical modules (retrieval, ingestion, agents, evaluation) live inside a small number of deployable services. A module is extracted only when load or team boundaries justify it (ADR-003).
3. **Security outside the LLM.** Authorization, tenant isolation and tool permissions are enforced by code and the database, never by prompts.
4. **One schema, one owner.** `database/migrations` is the single source of truth; the api-gateway applies it with Flyway.
5. **Observable by default.** Correlation IDs flow web → gateway → ai-engine, logs are structured JSON, and health is explicit and honest.

## Runtime components (v0.1)
| Component | Tech | Responsibility | Port |
|---|---|---|---|
| `apps/web` | Next.js 16 (App Router, per-request rendering with a CSP nonce), React 19, Tailwind 4, TanStack Query | UI. Its `/api/*` routes are a backend-for-frontend (BFF), so internal URLs never reach the browser | 3000 |
| `services/api-gateway` | Java 21, Spring Boot 4.1, Spring Security 7, Flyway, springdoc 3.1 | Public REST API, authN/Z (deny-by-default), tenancy, schema migrations, orchestration | 8080 |
| `services/ai-engine` | Python 3.12+, FastAPI, Pydantic 2 | AI processing: model gateway, RAG strategies, agents, ingestion (as modules) | 8001 |
| PostgreSQL 16 + pgvector | | Relational data, vectors (HNSW, cosine), full-text (GIN), RLS tenant isolation | 5432 |
| Ollama (optional) | | Local LLM and embedding inference | 11434 |

## Request flow: health (implemented)
```
Browser ─GET /api/health─► web BFF ─GET /api/v1/health (X-Correlation-ID)─► api-gateway
                                                       ├─ DatabaseProbe: SELECT pgvector version     (required)
                                                       └─ AiEngineProbe: GET /health/ready ──► ai-engine (optional)
                                                                              ├─ database (required)
                                                                              └─ ollama  (optional)
```
Status rules: a required dependency down → `down` (HTTP 503); an optional one down → `degraded` (HTTP 200).

## Model gateway (v0.2)
```
Browser ─► web BFF /api/chat ─► gateway /api/v1/chat/completions ─► ai-engine /v1/chat/completions
           (server-held API key)  (API-key auth, allow-list,           ├─ ProviderRegistry: built-in "ollama" + org providers (DB, keys decrypted in memory, SSRF re-check)
                                   org from principal, 1 MiB limit,    ├─ ModelService: candidates = [model, ...fallbacks]; fallback only before the first token
                                   SSE flushed per chunk)              ├─ Adapters: OllamaProvider · OpenAICompatibleProvider
                                                                       └─ UsageSink → model_usage (tokens measured/estimated, cost, latency)
```
Model ids are `<provider>/<model>`, e.g. `ollama/qwen3:8b` or `groq/llama-3.3-70b-versatile` (only the first `/` separates them).

## Database roles (v0.2)
| Role | Used by | Can |
|---|---|---|
| owner (`POSTGRES_USER`, superuser in Docker) | Flyway migrations only | everything |
| `ragz_app` | api-gateway runtime, ai-engine | read/write data, **subject to RLS**; append-only audit events; no DDL |

## Document ingestion (v0.3)
```
browser ──raw bytes──▶ web BFF ──▶ gateway (Content-Length ≤ 50 MiB, streamed) ──▶ ai-engine
  ai-engine: stream to temp file (SHA-256 + size) → detect type by content → dedupe/version
             → document_versions + ingestion_jobs (queued) → move file to storage → 202
  worker:    claim_ingestion_job() [SECURITY DEFINER, SKIP LOCKED] → tenant(org) →
             extract (thread, timeout) → chunk (structure-aware) → embed (batches of 32 via ModelService)
             → one transaction: lock doc, verify newest version, replace chunks, mark indexed
  janitor:   requeue_stale_ingestion_jobs() for jobs whose heartbeat stopped
```
- Files live on a volume under generated keys `org/document/vN/random` (ADR-016). Chunks keep `page_number`, the heading path and `document_version` for citations.
- Embeddings of any supported size share `document_chunks`, with a partial HNSW index per dimension (ADR-014).
- The queue is a PostgreSQL table (ADR-015): no extra infrastructure, horizontally shareable through `SKIP LOCKED`.

## Conversational RAG (v0.4)
```
POST /knowledge-bases/{id}/chat ─▶ store user message
  ├─ follow-up? condense with the chat model (history within a token budget) ─▶ standalone query
  ├─ plan (v0.6): rules ─▶ chitchat? fixed reply │ identifiers? keyword-weighted │ multi-part/comparison?
  │    model decomposes (rules fall back) │ expand? + rephrasings ─▶ queries × knowledge bases
  ├─ retrieve (v0.5): vector ∥ keyword ─▶ rank fusion ─▶ optional rerank ─▶ keep evidence
  │    (semantic score ≥ min_score OR ≥ 50% of query terms); filters applied in SQL
  ├─ corrective (v0.7): grade (scores; model for borderline) ─▶ none left or parts uncovered?
  │    rewrite + retry (≤ 2, results need model confirmation) ─▶ still none? optional web (W#)
  ├─ none left? ─▶ "insufficient evidence" (no answer model call)       [evidence gate]
  └─ prompt = system rules + history + <source id="S1">…</source>… (neutralized, untrusted data)
       ─▶ ModelService.stream (fallback, usage, cost) ─▶ parse [S#]/[W#] against retrieved ids
       ─▶ verify cited sentences (lexical; optional model) ─▶ flags in done + stored
       ─▶ store assistant message (status, citations snapshot, usage) ─▶ SSE done
```
See ADR-017 (grounding contract) and ADR-018 (prompt-injection posture).

## Agentic RAG (v0.8)
```
POST /knowledge-bases/{id}/agent-runs ─▶ agent_runs row (budgets, options)        [org from the principal]
  loop (state = steps in the DB):
  ├─ budget check in code: steps · model calls (1 kept for the answer) · tokens · cost · wall time
  ├─ model ─▶ one JSON decision {note, action, input}   (<think> discarded; transcript = prior steps,
  │          each observation inside <observation> tags, neutralized)
  ├─ action "answer" ─▶ leave loop
  ├─ unknown tool ─▶ refused │ invalid input ─▶ error fed back │ same call as before ─▶ refused
  │    (3 consecutive ─▶ stop: loop_detected / invalid_output)
  ├─ side_effects tool ─▶ step awaiting_approval + agent_approvals row ─▶ run paused, NOT executed
  │    POST …/approvals/{id} {approve} (X-Actor from the gateway) ─▶ execute or deny ─▶ resume from DB
  └─ read-only tool (search · list_documents · read_document · web_search*) ─▶ observation + evidence
       ─▶ agent_steps row (note, tool, validated input, observation, evidence, status, ms)
  answer: evidence ─▶ S#/W# sources (dedupe, ≤ 8, context budget) ─▶ none? "insufficient evidence"
     (no model call) ─▶ rag/prompt.build_messages ─▶ ModelService.complete ─▶ citations ⊆ sources
     ─▶ verify ─▶ run row (answer, citations, verification, usage, status, stop_reason)
```
`* only when the server has a web search URL and the run asks for it.` See ADR-024.

## GraphRAG (v0.9)
```
indexing (graph_model set): chunks + embeddings ─▶ per passage: model JSON ─▶ validate (types, names must
  occur in the passage, bounds) ─▶ same transaction as the chunks: upsert entities (one per name) and
  relations, link both to the chunk (kg_mentions, kg_relation_evidence) ─▶ prune facts no chunk supports
  ─▶ drop topic summaries ─▶ [optional: replace the knowledge base's copy in Neo4j]

graph search: question ─▶ entities named in it (whole words) ─▶ relations ≤ 2 hops (question's relations
  first) ─▶ the chunks stating them (PostgreSQL, RLS, filters) ─▶ RRF with hybrid ─▶ graph_score/facts
global question ("main themes"): topic summaries (label propagation + model summary, each citing its passages)
```
PostgreSQL is the source of truth; Neo4j, when configured, only answers traversal (link, relations) and
falls back to PostgreSQL on any error. See ADR-025.

## Multimodal ingestion (v0.10)
```
extract (text, tables as rows, empty pages kept) ─▶ media stage (pdf/docx/image):
  scanned page? ─▶ pdftoppm (sandbox) ─▶ Pillow clean ─▶ asset(page) ─▶ tesseract (sandbox) ─▶ OCR section
  images (upload, PDF, DOCX) ─▶ Pillow clean (limits, re-encode PNG) ─▶ asset(image)
       ─▶ tesseract ─▶ OCR section │ vision model (opt-in) ─▶ image_description section
  ─▶ guard (no text at all → failed: no_text) ─▶ chunk (tables by rows, header repeated) ─▶ embed ─▶ store
     (chunks, assets and the previous version's asset removal in one transaction; old files deleted after)
sandbox: python -I -S launcher sets RLIMIT_AS/CPU/FSIZE/NOFILE/CORE ─▶ exec tool; no shell, timeout, minimal env
prompts: content="text read by OCR…" │ content="table" │ content="image description" (+ system rule 7)
```
See ADR-026.

## Structured data (v0.11)
```
upload CSV/XLSX ─▶ parse (stdlib csv │ defusedxml, limits) ─▶ type + safe names ─▶ data_tables / data_rows (RLS)
PostgreSQL DSN ─▶ validate ─▶ URL guard (pinned address) ─▶ read-only session ─▶ snapshot of picked columns ─┘
                    connection: AES-GCM(org, source, purpose), never returned
question ─▶ schema prompt (allowed columns, neutralized samples) ─▶ model writes SQL
         ─▶ sandbox: fresh in-memory SQLite with ONLY allowed tables/columns in scope
            authorizer (SELECT, loaded columns, pure functions) · query_only · limits · 3 s · ≤ 200 rows
         ─▶ source D1 (table + its SQL, kind="query result", rule 8) ─▶ chat answer / agent evidence
```
See ADR-027.

## Connectors and MCP (v0.12)
```
connector (web │ github │ folder) ─▶ items (id, file name, link, version tag) ─▶ unchanged? skip
   ─▶ upload path (detect by content, generated key, document version + job) ─▶ worker indexes
   ─▶ items gone after a complete listing ─▶ document deleted          (one running sync per connector)

agent ─▶ Toolbox: built-in tools + mcp_<server>_<tool> (enabled tools of working servers)
   ─▶ JSON Schema check ─▶ read-only? run : wait for a stored approval
   ─▶ McpClient: server/discover (2026-07-28) │ initialize (2025-xx)
        HTTP: URL guard each request, no redirects, ≤ 2 MB │ stdio: operator command, rlimits, no shell
   ─▶ neutralized <observation> ─▶ evidence T1 (kind="tool result", rule 9)

app ─▶ gateway POST /api/v1/mcp (API key → org, Origin check, MCP headers only) ─▶ engine /v1/mcp
   ─▶ list_knowledge_bases │ search_knowledge_base │ ask_knowledge_base (cited)
```
See ADR-028.

## Memory (v0.13)
```
chat turn ─▶ answer (with recalled <memory> blocks, rule 10) ─▶ user message mentions "I/my/we"?
   ─▶ model sees ONLY that message ─▶ validate (about the user, grounded, ≤200 chars, no secrets)
   ─▶ de-dup / replace older similar fact (history kept) ─▶ memories (RLS + per-user filter)
agent run finished ─▶ episode (question, status, cited titles)     every 6 user messages ─▶ summary
recall: embedding similarity (same model) or word overlap + small priors ─▶ ≤ 5 memories, ≤ 1,500 chars
```
See ADR-029.

## Multi-agent orchestration (v0.14)
```
task ─▶ supervisor plan (≤4 steps, validated in code; optional human review/edit)
   ─▶ step i: v0.8 agent run (role tool allow-list, own task only, budget = min(per-agent, shared left))
        └─ side-effect tool ─▶ whole orchestration awaiting_approval ─▶ decide ─▶ continue from the DB
   ─▶ all evidence ─▶ build_messages ─▶ answer ─▶ verify ─▶ unsupported? one verifier run ─▶ rewrite once
orchestrations (V14, RLS) 1─n agent_runs(orchestration_id, step_index, role) 1─n agent_steps
```
See ADR-030.

## Workspace, keys and SDKs (v0.15)
```
browser ──▶ web proxy.ts (nonce CSP per request) ──▶ pages ──▶ BFF /api/* ──▶ gateway
other apps ──SDK (TS/Python, generated from sdks/openapi.json)──▶ gateway /api/v1 (Bearer rgz_<org>_<secret>)
gateway ApiKeyStore: SET app.current_org = <org from key>; SELECT … WHERE key_hash = sha256(key)   (RLS-scoped, 30 s cache)
chat / agent {"prompt": {id, version, variables}} ──▶ prompts/render.py ({{name}} only) ──▶ user message
```
See ADR-031.

## Workflows (v0.16)
```
editor (React Flow + panel) ──PUT draft──▶ graph.validate ──publish──▶ immutable version (V16, DB trigger)
manual/API · schedule (cron, claim_due_workflow_schedules) · signed webhook (HMAC, window, replay table)
   ──▶ workflow_runs (queued) ──claim_workflow_run──▶ WorkflowEngine (one background worker per process)
         topological order; each node ─▶ workflow_run_steps (output, usage, timing) before the next
         condition/approval branches · shared budgets · side effects ─▶ workflow_approvals (pause) ─▶ decision ─▶ queued
         nodes: trigger, prompt, retrieve, answer (RAG), agent, multi_agent, sql, mcp_tool, condition, approval, transform, output
```
See ADR-032.

## Evaluation (v0.17)
```
dataset (immutable versions, V17) ──▶ experiment (1-4 configs: RAG settings | prompt version | workflow version)
   ──claim_eval_experiment──▶ ExperimentRunner: for each (config, question): answer → metrics in code (+ optional judge)
         └─ eval_results row stored before the next pair (resume, stop, shared budgets)
   ──▶ summary: per-config means · paired permutation tests vs baseline · suggestion · gate verdict
suggestion ──request──▶ eval_promotions (pending) ──human approval──▶ knowledge_bases settings + answer_defaults (previous kept; rollback)
gates: on demand (API/SDK, CI) or cron (claim_due_eval_gates) ──▶ experiment with thresholds ──▶ passed / failures
```
See ADR-033.

## Data model (V1)
`organizations` → `users`, `knowledge_bases` → `documents` → `document_chunks` (embedding `vector(768)`, generated `tsvector`, `parent_chunk_id` for parent-child retrieval) and `audit_events`. Every tenant-owned table has `organization_id` and a **forced RLS policy** keyed on the session setting `app.current_org`. When the setting is missing, queries return zero rows (fail closed).

## Planned evolution
| Milestone | Change |
|---|---|
| v0.3 ✅ | Ingestion pipeline (async jobs table + worker in ai-engine), embedding batches, document versioning (see above) |
| v0.4–v0.14 ✅ | RAG modules (chat, hybrid retrieval, routing, corrective, agent, graph, multimodal, structured data, connectors and MCP, memory, multi-agent), each with its own tests and benchmarks |
| v0.18 | OIDC resource server (JWT), RBAC, per-request `SET app.current_org`, audit trail |
| v0.19 | OpenTelemetry tracing, Prometheus metrics, Grafana dashboards, Langfuse |
