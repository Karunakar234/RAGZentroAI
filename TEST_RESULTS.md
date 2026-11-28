# Test Results

_Updated: 2026-11-28 (v0.2.0) · Local: Linux sandbox, Python 3.13.18, Node 22.23.5, PostgreSQL 16.15 + pgvector 0.6.0, Google Chrome · CI: GitHub Actions ubuntu-latest, Temurin 21, pgvector/pgvector:pg16 (pgvector 0.8.7), Ollama (latest) with `qwen3:0.6b` + `all-minilm`._

CI run [46121370835](https://github.com/Karunakar234/RAGZentroAI/actions/runs/46121370835) on `feat/v0.2-model-gateway@807b609`: **7/7 jobs green**. Only results that actually ran are counted.

| Suite | Where | Discovered | Executed | Passed | Failed | Skipped | Blocked | Coverage |
|---|---|---|---|---|---|---|---|---|
| database behavioural checks (as `ragz_app`) | local + CI | 12 | 12 | 12 | 0 | 0 | 0 | n/a |
| ai-engine (pytest; unit + fake servers + real Postgres as `ragz_app`) | local + CI | 79 | 74 | 74 | 0 | 5 (live-LLM tests, run in the LLM job) | 0 | **91.8%** lines+branches |
| ai-engine **live LLM** (real Ollama + real models, no fakes) | CI | 6 | 6 | 6 | 0 | 0 | 0 | n/a |
| api-gateway (JUnit 5, incl. Flyway on real Postgres) | CI | 36 | 36 | 36 | 0 | 0 | 0 | JaCoCo artifact (% not read) |
| web unit (Vitest) | local + CI | 31 | 31 | 31 | 0 | 0 | 0 | 51.7% statements overall (core libs higher; pages covered by E2E) |
| web E2E + axe (Playwright, desktop + mobile) | local + CI | 32 | 29 | 29 | 0 | 3 (intentional, desktop-only) | 0 | n/a |
| tutorials | local + CI | 21 | 21 | 21 | 0 | 0 | 0 | n/a |
| full-stack smoke (Docker Compose, real containers) | CI | 13 assertions | 13 | 13 | 0 | 0 | 0 | n/a |
| **Total** | | **230** | **222** | **222** | **0** | **8** | **0** | |

## What the live-LLM job proves (real model, no simulation)
Model discovery with capabilities · non-streaming chat with **measured** token counts and $0 local cost · SSE streaming (`start`, ≥ 2 `delta`, `done`) · **fallback** from a model that isn't installed to a working one · embeddings with consistent dimensions. The job is configured to **fail, not skip**, when Ollama is missing (`RAGZ_REQUIRE_OLLAMA=1`).

## What the full-stack smoke test proves (real containers)
- **Health:** the gateway reports the database UP and the ai-engine reachable, and the web BFF lists all components.
- **Auth boundary:** unknown routes and unauthenticated `/api/v1/models` both return 401.
- **Database role:** the ai-engine connects with `rls_enforced: true`.
- **Model API:** an authenticated models call works through gateway → engine.
- **Provider key handling:** creating a provider with a key returns `has_api_key` but no key text, and the **plaintext key is absent from the database**.
- **Internal token:** the ai-engine refuses calls without it.
- **Web path:** the web BFF reaches the gateway using the server-side key.

## Defects found by tests during v0.2 (all fixed)
| Found by | Defect | Severity |
|---|---|---|
| real-Postgres integration tests | Services connected as the Postgres **superuser**, which bypasses RLS even with `FORCE`, so tenant isolation was not enforced for services (also affected the v0.1 Compose stack) | **High** |
| CI (ai-engine) | SSRF guard rejected IPv6 loopback `::1` (Python marks it "reserved") | Medium |
| CI smoke (Docker) | Empty `RAGZ_INTERNAL_API_TOKEN` from Compose treated as a configured token, so every gateway → engine call got 401 | High (availability) |
| CI (gateway) | Extra record constructor broke Spring Boot configuration binding | High (startup) |
| axe (mobile) | Horizontally scrollable table not keyboard-focusable | Medium (a11y) |
| live-LLM job | Test assumed a model id without Ollama's `:latest` tag | Test-only |

## Static checks & scans
| Check | Result |
|---|---|
| ai-engine `ruff check` / `ruff format --check` / `mypy --strict` | pass / pass / pass (20 files) |
| web `eslint --max-warnings=0` / `tsc --noEmit` / `next build` | pass / pass / pass |
| api-gateway `mvn verify` (CI) | pass |
| `docker compose build` + stack start (CI) | pass |
| `npm audit --audit-level=high` | 0 vulnerabilities |
| `pip-audit` (ai-engine runtime deps) | no known vulnerabilities (CI) |
| Java dependency scan | not configured yet (see SECURITY_REPORT) |
