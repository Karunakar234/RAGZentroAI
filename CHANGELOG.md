# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/). Versioning: SemVer (0.x = pre-release).

## [0.2.0] - 2026-11-28: Universal AI model gateway
### Added
- **Model gateway (ai-engine `llm` module):** provider interface; **Ollama** adapter (capability detection, `think=false` for thinking models) and **OpenAI-compatible** adapter (OpenAI, Groq, DeepSeek, OpenRouter, Mistral, xAI, LM Studio, vLLM); `GET /v1/models`, `POST /v1/chat/completions` (JSON or SSE `start`/`delta`/`done`/`error`), `POST /v1/embeddings`, provider CRUD and `GET /v1/usage/summary`.
- **Automatic fallback** to up to 3 models, before the first token only; invalid requests are never retried.
- **Usage & cost accounting** per request (`model_usage`): measured vs estimated tokens, cost from user-configured prices (local = $0, unknown = null), latency, fallback origin, correlation ID.
- **Encrypted provider API keys** (AES-256-GCM bound to organization + provider, `RAGZ_SECRETS_KEY`).
- **SSRF guard** for provider URLs.
- **api-gateway:** bootstrap API-key authentication (`RAGZ_API_KEY`), `dev-open` development flag (refused in production), allow-listed streaming proxy for the model API with body limits.
- **web:** Playground, Models & Providers and Cost & Tokens pages; BFF routes; SSE client parser.
- **Database:** V2 (default organization, `model_providers`, `model_usage`, RLS) and V3 (least-privilege `ragz_app` role).
- **CI:** real-LLM end-to-end job (Ollama + `qwen3:0.6b` / `all-minilm`); much stronger full-stack smoke test.
### Security
- **SEC-001 (High):** services previously connected as the Postgres superuser, which bypasses row-level security. They now use `ragz_app`; migrations run as the owner; readiness reports `rls_enforced`.
### Fixed
- SSRF guard rejected IPv6 loopback `::1`.
- Blank secrets passed by Docker Compose (`""`) were treated as configured.
### Upgrade notes
- New `.env` values: `RAGZ_DB_APP_PASSWORD` (required), `RAGZ_API_KEY`, `RAGZ_SECRETS_KEY`, optional `RAGZ_AUTH_DEV_OPEN`.
- **Existing Docker volume from v0.1:** the init script only runs on a new volume. Either recreate it (`docker compose down -v`, which deletes local data) or run once:
  `docker compose exec postgres psql -U ragzentro -c "ALTER ROLE ragz_app LOGIN PASSWORD '<RAGZ_DB_APP_PASSWORD>'"` (after the gateway has applied V3).

## [0.1.1] - 2026-11-28: Fixes from the first CI run
### Fixed
- **api-gateway** failed to start: `CorsConfigurationSource` was injected by type, but Spring MVC's `mvcHandlerMappingIntrospector` implements it too. Spring Security now resolves the named `corsConfigurationSource` bean via `Customizer.withDefaults()`. All 24 gateway tests pass.
- **web Docker image** failed to build because `apps/web/public/` was empty (git does not track empty folders). Added a PWA icon (`public/icon.svg`), wired it into the manifest and metadata, and added an E2E check that every manifest icon is served.
### Changed
- CI smoke test now proves service wiring (database UP, ai-engine reachable from the gateway, BFF lists all components, unknown routes → 401) instead of accepting any HTTP 200.
- GitHub Actions moved to Node 24-based major versions (checkout/setup-java/setup-node v5, setup-python v6, upload-artifact v5).

## [0.1.0] - 2026-11-27: Project foundation
### Added
- Monorepo layout (`apps/`, `services/`, `packages/`, `database/`, `tutorials/`, …) with root docs and project tracking files.
- **apps/web**: Next.js 16 app shell in the Midnight Liquid Glass style (collapsible sidebar with feature-based navigation, light/dark mode, reduced-motion support), home dashboard with live **System status**, BFF route `/api/health`, PWA manifest, security headers, Vitest unit tests and Playwright E2E + axe accessibility tests.
- **services/api-gateway**: Spring Boot 4.1 / Java 21 service with deny-by-default Spring Security, CORS allow-list, CSP and security headers, correlation-ID filter, aggregated `/api/v1/health` (probes run in parallel on virtual threads), Actuator liveness/readiness, Flyway migrations, OpenAPI docs, JUnit tests.
- **services/ai-engine**: FastAPI service with typed settings, structured JSON logs, correlation IDs, `/health/live`, `/health/ready` (PostgreSQL+pgvector required, Ollama optional), internal-token auth with production fail-fast, pytest suite (98% coverage), ruff and strict mypy.
- **database**: V1 baseline schema (organizations, users, knowledge bases, documents, chunks with `vector(768)` HNSW + full-text GIN, audit events) with forced row-level security, plus executable behavioural checks.
- Docker Compose stack (Postgres+pgvector, gateway, ai-engine, web, optional Ollama) and Dockerfiles that run as non-root users.
- GitHub Actions CI: migrations, ai-engine, api-gateway, web (unit + E2E + audit), tutorials, Docker build + full-stack smoke test.
### Changed
- The original 12 learning apps moved to `tutorials/` (unchanged behaviour; 21 tests still pass).
