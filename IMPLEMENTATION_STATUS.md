# Implementation Status

_Last updated: 2026-11-27 · Current version: **0.1.0** · Previous: none (first release)_

Legend: ✅ verified by tests that actually ran · 🟡 implemented, verification pending · ⬜ not started

## v0.1 — Project foundation
| Area | Item | Status | Evidence |
|---|---|---|---|
| Repo | Monorepo layout, root docs, tracking files, `.env.example` | ✅ | this commit |
| Repo | Learning apps preserved in `tutorials/` | ✅ | 21/21 tests pass |
| Database | V1 schema: tenancy, knowledge, chunks (`vector(768)` HNSW + tsvector GIN), audit | ✅ | applied to PostgreSQL 16.15 + pgvector 0.6.0 |
| Database | Forced RLS tenant isolation (fails closed) | ✅ | 7 behavioural checks pass; a mutation test (RLS disabled) fails as expected |
| ai-engine | FastAPI app, settings, JSON logs, correlation IDs, security headers | ✅ | 22 tests, 98% coverage |
| ai-engine | `/health/live`, `/health/ready` (DB required, Ollama optional) | ✅ | integration tests against real Postgres; manual run returned `degraded` (no Ollama) |
| ai-engine | Internal token auth + production fail-fast; docs hidden in prod | ✅ | tests |
| ai-engine | ruff, strict mypy, uv lockfile, pip-audit | ✅ | clean |
| api-gateway | Spring Boot 4.1 service: security, CORS, CSP, correlation IDs, health aggregation, OpenAPI, Flyway | 🟡 | **not compiled here**: Maven Central blocked in the dev sandbox (HTTP 403). Sources pass a javac syntax check. First CI run is the verification |
| api-gateway | 24 JUnit tests (unit, MockMvc security, Flyway integration) | 🟡 | written, not yet executed |
| web | Next.js 16 shell (Midnight Liquid Glass), nav for all 30 modules with milestones, light/dark, reduced motion | ✅ | build OK; E2E |
| web | Live System status via BFF `/api/health` + TanStack Query polling | ✅ | unit + E2E (real "gateway unreachable" path + mocked healthy path) |
| web | Lint (0 warnings), strict typecheck, 15 unit tests, 14 E2E + 2 intentional skips, axe (no serious/critical) | ✅ | local run |
| web | PWA manifest | ✅ | build output |
| web | Mobile navigation menu | ⬜ | sidebar hidden below `md`; only Home exists today |
| Infra | Docker Compose (postgres, gateway, ai-engine, web, optional ollama) | 🟡 | `docker compose config` valid; images not built here (no Docker daemon) |
| Infra | GitHub Actions CI (6 jobs incl. full-stack smoke test) | 🟡 | YAML valid; first run pending |

**v0.1 acceptance:** _not yet marked complete._ The remaining gate is a green CI run (gateway build/tests + Docker smoke test).

## Overall progress
1 of 20 releases code-complete; 0 of 20 fully verified. (Counted by releases, not by estimated effort.)

## Next milestone: v0.2 Universal AI model gateway
Acceptance criteria:
1. `LLMProvider` interface (chat, stream, embed, capabilities) with **Ollama** and **OpenAI-compatible** adapters (covers LM Studio, OpenRouter, Groq, DeepSeek…).
2. Gateway endpoints: `GET /api/v1/models`, `POST /api/v1/chat/completions` (SSE streaming), auth placeholder behind a feature flag.
3. Token usage + cost estimate recorded per request (new table `model_usage`).
4. Automatic fallback to a secondary provider on failure/timeout (tested with simulated failures).
5. Provider API keys encrypted at rest (pgcrypto/AES-GCM), never returned or logged (tested).
6. Playground page in web: model picker + streaming chat.
