# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/). Versioning: SemVer (0.x = pre-release).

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
