# Test Results

_Updated: 2026-11-28 (v0.3.0) · Local: Linux sandbox, Python 3.13.18, Node 22.23.5, PostgreSQL 16.15 + pgvector 0.6.0, Google Chrome · CI: GitHub Actions ubuntu-latest, Temurin 21, pgvector/pgvector:pg16 (pgvector 0.8.7), Ollama (latest) with `qwen3:0.6b` + `all-minilm`._

CI run [46203808952](https://github.com/Karunakar234/RAGZentroAI/actions/runs/46203808952) on `feat/v0.3-ingestion@38825c5`: **7/7 jobs green**. Only results that actually ran are counted.

| Suite | Where | Discovered | Executed | Passed | Failed | Skipped | Blocked | Coverage |
|---|---|---|---|---|---|---|---|---|
| database behavioural checks (as `ragz_app`) | local + CI | 18 | 18 | 18 | 0 | 0 | 0 | n/a |
| ai-engine (pytest; unit + fake servers + **real Postgres as `ragz_app`**, incl. 16 ingestion integration tests) | local + CI | 129 | 124 | 124 | 0 | 5 (live-LLM tests, run in the LLM job) | 0 | **92.0%** lines+branches |
| ai-engine **live LLM** (real Ollama + real models, no fakes) | CI | 6 | 6 | 6 | 0 | 0 | 0 | n/a |
| api-gateway (JUnit 5, incl. Flyway V1–V4 on real Postgres) | CI | 41 | 41 | 41 | 0 | 0 | 0 | JaCoCo artifact (% not read) |
| web unit (Vitest) | local + CI | 36 | 36 | 36 | 0 | 0 | 0 | not re-measured this iteration |
| web E2E + axe (Playwright, desktop + mobile) | local + CI | 44 | 41 | 41 | 0 | 3 (intentional, desktop-only) | 0 | n/a |
| tutorials | local + CI | 21 | 21 | 21 | 0 | 0 | 0 | n/a |
| full-stack smoke (Docker Compose, real containers, **real Ollama embeddings**) | CI | 21 assertions | 21 | 21 | 0 | 0 | 0 | n/a |
| **Total** | | **316** | **308** | **308** | **0** | **8** | **0** | |

**Flakiness note:** in the run before this one, one E2E test (unsupported-file message, mobile) failed once and passed on retry. The cause was a file selected before React hydration attached the handler. The test now waits for client data first. It passed in 108 local repetitions and in the final CI run with no retries.

## What the v0.3 ingestion tests prove
- **Unit (34):**
  - Content-based type detection: spoofed extensions, binary-as-text, non-UTF-8, empty files, encrypted or legacy Office files.
  - Extraction from **programmatically generated** PDF (pages) and DOCX (headings, tables) files.
  - XML entity-expansion refusal; HTML script stripping; Markdown code fences.
  - Chunk size, overlap and section boundaries.
  - Storage keys cannot escape the root; file-name cleaning.
- **Integration against real PostgreSQL as `ragz_app` (16)**, using the full app with a fake embedding model (deterministic 384-dimension vectors):
  - Upload → worker → indexed → chunks → search.
  - PDF and DOCX page and heading metadata.
  - Duplicates and versioning: v1 stays searchable until v2 is indexed; three quick uploads leave only v3.
  - Rejections write nothing and leave no temp files.
  - Permanent failure gets no retry; temporary failure is retried then succeeds; retries can be exhausted.
  - Stale running job recovered; background worker picks up uploads automatically.
  - Re-index; delete removes the stored file; knowledge-base delete.
  - **Tenant isolation on every route**; 503 when no database is configured.
- **Gateway (5):** raw bytes forwarded unchanged (300 KB, byte-for-byte) with an encoded file name and server-controlled headers; 401 / 411 / 413 / 415 / 400 rejections before anything is forwarded; every allow-listed route; id and paging validation.
- **Web:** 5 unit tests (file pre-check, status text) and 12 E2E runs (6 tests × desktop/mobile), covering:
  - Listing and creating knowledge bases, with only embedding models offered.
  - Overlap validation.
  - Document explorer with chunk heading paths and search scores.
  - Raw-byte upload, with polling until indexed.
  - Unsupported-file message.
  - Real "gateway down" path.
  - Axe on both pages.
- **Full stack in Docker with real Ollama `all-minilm` (CI):**
  - Create a knowledge base: the 384-dimension size is detected.
  - Upload Markdown → **indexed with 2 chunks**.
  - Re-upload under another name → `duplicate`.
  - Fake PDF → **415**.
  - Search for "how long do I have to ask for a refund" → top hit is the refund chunk (0.668 vs 0.148).
  - Upload through the web BFF.
  - Delete → 204, then 404, **0 chunks in the database and 0 files on the volume**.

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

_Counting note: smoke-test "assertions" are the distinct `test`/`jq -e` checks in the CI script (recounted this iteration; v0.2's figure of 13 counted some checks differently)._
