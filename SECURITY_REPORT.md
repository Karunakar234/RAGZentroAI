# Security Report

_Version 0.1.0 · 2026-11-27_

## Controls implemented (verified unless noted)
| Control | Where | Verified by |
|---|---|---|
| Deny-by-default API (401 for all non-public routes) | gateway `SecurityConfig` | JUnit (pending CI) |
| Tenant isolation via forced RLS, fail-closed | DB V1 | `checks.sql` + mutation test ✅ |
| Cross-tenant write blocked | DB V1 | `checks.sql` ✅ |
| Service-to-service token (constant-time compare); required ≥32 chars in production | ai-engine | pytest ✅ |
| Secrets masked (`SecretStr`, masked `toString`) and never in health output or errors | ai-engine, gateway | pytest ✅ / JUnit (pending) |
| Generic 500 responses; details only in server logs | ai-engine, gateway | pytest ✅ / JUnit (pending) |
| Correlation-ID validation (blocks header/log injection) | all services | pytest ✅, Vitest ✅, JUnit (pending) |
| Security headers: nosniff, X-Frame-Options DENY, Referrer-Policy, Permissions-Policy, COOP; CSP on API | web, gateway | Playwright ✅ / JUnit (pending) |
| No `X-Powered-By` / server header leakage | web, ai-engine | Playwright ✅ |
| Internal URLs hidden from browsers (BFF) | web | Vitest ✅ |
| Strict CORS allow-list | gateway | JUnit (pending) |
| API docs can be disabled; ai-engine hides docs in production | both | pytest ✅ |
| Containers run as non-root; ports bound to 127.0.0.1 | Dockerfiles, compose | review only |
| Dependency scanning | CI | npm audit ✅, pip-audit ✅ |

## Vulnerabilities identified / resolved
None identified in this iteration (scans clean). No findings were resolved, because none were open.

## Remaining risks (known gaps)
| Risk | Severity | Impact | Plan |
|---|---|---|---|
| No end-user authentication yet (all non-health routes simply return 401) | High once features exist | No feature endpoints exist yet, so there is no current exposure | OIDC resource server in v0.18; any v0.2+ feature endpoint must ship behind auth |
| Gateway does not yet set `app.current_org` per request | High once tenant data is served | RLS currently returns no rows (fail-closed) | Implement with auth |
| Health endpoints are public and reveal dependency versions (e.g. pgvector) | Low | Minor fingerprinting | Restrict details to authenticated admins in v0.18 |
| Web has no Content-Security-Policy yet (needs nonces for Next.js inline scripts) | Medium | Weaker XSS defence-in-depth | Nonce-based CSP via Next.js proxy in v0.15 |
| Java dependencies not yet vulnerability-scanned | Medium | Unknown | Enable Dependabot + OWASP dependency-check in CI |
| Default local Postgres credentials in examples | Low (local only) | Compose requires `POSTGRES_PASSWORD` to be set | Secret manager for production |
| Prompt-injection, PII redaction and tool-permission guardrails not built yet | n/a (no LLM features) | | `packages/guardrails` alongside v0.2–v0.8 |
