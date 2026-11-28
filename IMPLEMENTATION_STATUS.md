# Implementation Status

_Last updated: 2026-11-28 · Current version: **0.2.0** · Previous: 0.1.1_

Legend: ✅ verified by tests that actually ran (locally or in CI) · 🟡 implemented, verification pending · ⬜ not started

## v0.1: Project foundation (✅ complete, verified 2026-11-28)
Monorepo, Next.js / Spring Boot / FastAPI services, PostgreSQL + pgvector, RLS tenant isolation, health endpoints, Docker Compose, CI. Details in CHANGELOG 0.1.0 and 0.1.1.

## v0.2: Universal AI model gateway (✅ complete, verified 2026-11-28)
| Area | Item | Status | Evidence |
|---|---|---|---|
| Provider interface | `LLMProvider` protocol: list models, chat, stream, embed, price | ✅ | `ai_engine/llm/providers/base.py`; exercised by every adapter test |
| Adapters | **Ollama** (native API; capability detection from `/api/show`; `think=false` for thinking models) | ✅ | fake-server tests + **real Ollama with `qwen3:0.6b` / `all-minilm` in CI (6/6)** |
| Adapters | **OpenAI-compatible** (OpenAI, Groq, DeepSeek, OpenRouter, Mistral, xAI, LM Studio, vLLM…) incl. SSE with `include_usage` | ✅ | fake-server tests (JSON, SSE, keep-alives, missing usage, auth errors). No live cloud call (no keys in CI) |
| Discovery | `GET /api/v1/models`: all providers concurrently, per-provider up/down + error code | ✅ | tests + CI smoke |
| Streaming | SSE events `start` / `delta` / `done` / `error` from engine → gateway → web → browser, flushed per chunk | ✅ | engine, gateway (`AiProxyTest`), web (parser + E2E) |
| Fallback | Next model is tried only if a provider fails **before the first token**; invalid requests are never retried; a mid-stream failure ends with an `error` event | ✅ | fake + **real** (missing local model → fallback) |
| Accounting | Per-request usage row: tokens (measured vs estimated), cost (from user prices; local = $0; unknown = null), latency, fallback origin, error type, correlation ID | ✅ | unit + real-Postgres integration tests |
| Costs UI | Cost & Tokens page, per model; flags estimated counts and missing prices | ✅ | E2E |
| Secrets | Provider API keys AES-256-GCM encrypted, bound to org + provider; never returned or logged; hint = last 4 | ✅ | unit (tamper/rebind/key-change) + DB (plaintext absent) + **CI smoke on real containers** |
| SSRF | Provider URLs: http(s) only, no credentials, DNS-resolved; link-local/metadata always blocked; private only when allowed (dev default) | ✅ | 20 URL cases incl. IPv6 + mapped IPv4 |
| Auth | Bootstrap API key (`Authorization: Bearer`, ≥ 32 chars, SHA-256 + constant-time compare); `dev-open` feature flag refused in production | ✅ | `ApiKeyAuthenticationFilterTest`, `AiProxyTest`, smoke |
| Gateway proxy | Allow-listed routes only; org ID from the principal (client value ignored); caller's Authorization never forwarded; 1 MiB body limit; JSON only; URL parts validated | ✅ | `AiProxyTest` (6), `AiProxyEngineDownTest` |
| Least-privilege DB role | `ragz_app` (no superuser, no BYPASSRLS); migrations as owner; readiness reports `rls_enforced` and fails in production if bypassed | ✅ | checks.sql + integration + smoke (`rls_enforced: true` in Docker) |
| Web | Playground (model + fallback picker, system prompt, streaming, stop, usage/cost/latency, fallback badge), Models & Providers (presets, encrypted key entry, optional prices), Cost & Tokens | ✅ | 31 unit + 29 E2E + axe on every page |

**v0.2 acceptance criteria (from the v0.1 plan):**
1. Provider interface + Ollama + OpenAI-compatible adapters ✅
2. `GET /api/v1/models`, `POST /api/v1/chat/completions` (SSE), auth placeholder behind a feature flag ✅
3. Token usage + cost per request in `model_usage` ✅
4. Automatic fallback, tested with simulated **and real** failures ✅
5. API keys encrypted at rest, never returned or logged ✅
6. Playground page with model picker + streaming chat ✅

### Not in v0.2 (tracked, not claimed)
| Item | Planned |
|---|---|
| Native Anthropic / Gemini / Bedrock / Azure adapters (use OpenRouter or an OpenAI-compatible endpoint meanwhile) | v0.2.x / v0.4 |
| Tool/function calling and structured-output passthrough (capabilities are detected, but requests don't forward `tools`/`response_format` yet) | v0.8 |
| Vision input | v0.10 |
| Rate limiting and spending limits | v0.18 |
| Provider health history / circuit breaker | v0.19 |
| Editing a provider (delete + re-add today) | v0.15 |
| Mobile navigation menu; web Content-Security-Policy | v0.15 |

## Overall progress
2 of 20 releases verified complete (v0.1, v0.2). Counted by releases, not by estimated effort.

## Next milestone: v0.3 Document ingestion & indexing
Acceptance criteria:
1. Upload API (gateway → engine) for PDF, DOCX, MD, HTML, TXT with type/size validation (magic bytes, not only extensions).
2. Asynchronous ingestion jobs table + worker in ai-engine with progress, bounded retries and failed-job recovery.
3. Content hashing + duplicate detection per knowledge base; document versioning on re-upload.
4. Configurable chunking (size/overlap, structure-aware for Markdown/HTML) with page/section metadata for citations.
5. Batched embeddings through the v0.2 gateway into `document_chunks` (pgvector), recorded in `model_usage`.
6. Deleting a document removes its chunks and embeddings (verified).
7. Web: Knowledge Bases + Document Explorer pages with upload progress and per-document status.
8. Embedding-dimension strategy decided (revisit ADR-005) and implemented.
