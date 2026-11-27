# Test Results

_Run: 2026-11-27 · Environment: Linux sandbox, Python 3.13.18, Node 22.23.5, OpenJDK 21.0.13, PostgreSQL 16.15 + pgvector 0.6.0, Google Chrome (Playwright channel)._
Only results that were actually executed are reported as passed.

| Suite | Discovered | Executed | Passed | Failed | Skipped | Blocked | Coverage |
|---|---|---|---|---|---|---|---|
| database (`scripts/validate-migrations.sh`) | 7 checks | 7 | 7 | 0 | 0 | 0 | n/a |
| ai-engine (pytest, incl. 2 real-Postgres integration tests) | 22 | 22 | 22 | 0 | 0 | 0 | **98%** lines+branches |
| web unit (Vitest) | 15 | 15 | 15 | 0 | 0 | 0 | 48% overall statements (core logic: `health.ts` 95%, BFF route 92%; layout/shell are covered by E2E, not unit tests) |
| web E2E + accessibility (Playwright, desktop + mobile) | 16 | 14 | 14 | 0 | 2 (intentional: desktop-only features) | 0 | n/a |
| api-gateway (JUnit 5) | 24 | 0 | 0 | 0 | 0 | **24** | not measured |
| tutorials (pytest) | 21 | 21 | 21 | 0 | 0 | 0 | not measured |
| **Total** | **105** | **79** | **79** | **0** | **2** | **24** | |

**Blocked:** the api-gateway tests could not run because the sandbox's network policy refuses Maven Central (`repo.maven.apache.org` → HTTP 403), so dependencies could not be downloaded. They run in GitHub Actions (`api-gateway` job). The DB integration test there uses a pgvector service container.

## Static checks
| Check | Result |
|---|---|
| ai-engine `ruff check` + `ruff format --check` | pass |
| ai-engine `mypy --strict` | pass (5 files) |
| web `eslint --max-warnings=0` | pass |
| web `tsc --noEmit` (strict) | pass |
| web `next build` | pass |
| api-gateway `javac` syntax check (no deps) | pass. All 100 errors were unresolved dependencies, with no syntax errors |
| `docker compose config` | pass |
| CI workflow YAML parse | pass |

## Dependency vulnerability scans
| Scope | Tool | Result |
|---|---|---|
| web | `npm audit --audit-level=high` | 0 vulnerabilities |
| ai-engine | `pip-audit` (runtime deps from uv.lock) | No known vulnerabilities |
| api-gateway | n/a | not scanned (deps not downloadable here). Add OWASP dependency-check / GitHub Dependabot |
