# Test Results

_Updated: 2026-11-28 (v0.1.1) · Local: Linux sandbox, Python 3.13.18, Node 22.23.5, PostgreSQL 16.15 + pgvector 0.6.0, Google Chrome · CI: GitHub Actions ubuntu-latest, Temurin 21, pgvector/pgvector:pg16 (pgvector 0.8.7). CI run [46117991384](https://github.com/Karunakar234/RAGZentroAI/actions/runs/46117991384): 6/6 jobs green._
Only results that were actually executed are reported as passed.

| Suite | Discovered | Executed | Passed | Failed | Skipped | Blocked | Coverage |
|---|---|---|---|---|---|---|---|
| database (`scripts/validate-migrations.sh`) | 7 checks | 7 | 7 | 0 | 0 | 0 | n/a |
| ai-engine (pytest, incl. 2 real-Postgres integration tests) | 22 | 22 | 22 | 0 | 0 | 0 | **98%** lines+branches |
| web unit (Vitest) | 15 | 15 | 15 | 0 | 0 | 0 | 48% overall statements (core logic: `health.ts` 95%, BFF route 92%; layout/shell are covered by E2E, not unit tests) |
| web E2E + accessibility (Playwright, desktop + mobile) | 18 | 16 | 16 | 0 | 2 (intentional: desktop-only features) | 0 | n/a |
| api-gateway (JUnit 5, in CI, incl. Flyway on real Postgres) | 24 | 24 | 24 | 0 | 0 | 0 | JaCoCo report uploaded as CI artifact (% not yet read) |
| tutorials (pytest) | 21 | 21 | 21 | 0 | 0 | 0 | not measured |
| full-stack smoke test (Docker Compose, CI) | 4 assertions | 4 | 4 | 0 | 0 | 0 | n/a |
| **Total** | **111** | **109** | **109** | **0** | **2** | **0** | |

**Note:** the api-gateway cannot be built in the Claude sandbox (Maven Central → HTTP 403), so its results come from GitHub Actions. History: the first CI run (0.1.0) had 17/24 passing, 7 errors from one root cause (ambiguous `CorsConfigurationSource` bean), fixed in 0.1.1.

**Smoke-test evidence (CI, real containers):** gateway `/api/v1/health` → database `UP` (pgvector 0.8.7, 3 ms), ai-engine `DEGRADED` (reachable, HTTP 200; Ollama not present in CI); web `/api/health` lists api-gateway, ai-engine and database; `GET /api/v1/anything` → 401.

## Static checks
| Check | Result |
|---|---|
| ai-engine `ruff check` + `ruff format --check` | pass |
| ai-engine `mypy --strict` | pass (5 files) |
| web `eslint --max-warnings=0` | pass |
| web `tsc --noEmit` (strict) | pass |
| web `next build` | pass |
| api-gateway `mvn verify` (CI) | pass |
| `docker compose config` / `docker compose build` (CI) | pass / pass (3 images) |
| CI workflow YAML parse | pass |

## Dependency vulnerability scans
| Scope | Tool | Result |
|---|---|---|
| web | `npm audit --audit-level=high` | 0 vulnerabilities |
| ai-engine | `pip-audit` (runtime deps from uv.lock) | No known vulnerabilities |
| api-gateway | n/a | not scanned (deps not downloadable here). Add OWASP dependency-check / GitHub Dependabot |
