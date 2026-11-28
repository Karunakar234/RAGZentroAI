# Security Report

_Version 0.2.0 · 2026-11-28_

## Vulnerabilities identified this iteration
| ID | Finding | Severity | Impact | Status |
|---|---|---|---|---|
| SEC-001 | Services connected to PostgreSQL as the superuser `POSTGRES_USER`. Superusers bypass row-level security even with `FORCE ROW LEVEL SECURITY`, so **tenant isolation was not enforced for service connections**. This included the v0.1 Compose stack, but v0.1 served no tenant data, so there was no exposure in practice | High | Cross-tenant read/write once tenant data exists | **Resolved**: V3 creates `ragz_app` (NOSUPERUSER, NOBYPASSRLS); services connect as it and migrations run as owner; readiness reports `rls_enforced` and fails in production if false; verified in CI with real containers |
| SEC-002 | SSRF guard treated IPv6 `::1` as forbidden (false positive, availability only) | Low | Local IPv6 providers rejected | **Resolved** |
| SEC-003 | Blank secrets from Compose were treated as configured values | Medium | Availability; risk of an "empty token" configuration being mistaken for a secured one | **Resolved**: blank = unset; production still requires a ≥ 32-char token |

## Controls implemented in v0.2 (all verified by tests)
| Control | Where |
|---|---|
| Provider API keys encrypted with AES-256-GCM. The AAD binds each ciphertext to its organization + provider, so a copied ciphertext won't decrypt elsewhere. The key comes from `RAGZ_SECRETS_KEY` (32 bytes, required in production), and only a last-4 hint is ever returned | ai-engine `llm/secrets.py` |
| Keys are never returned or logged; validation errors never echo submitted values | ai-engine API, tests |
| SSRF protection for provider URLs: scheme/credential/fragment checks; DNS resolution with every address checked; link-local, cloud metadata, multicast and reserved always blocked; private/loopback only when allowed (refused by default in production); redirects not followed; re-checked on every use | ai-engine `llm/url_guard.py` |
| Upstream errors mapped to typed, generic messages; upstream bodies, URLs and keys never reach clients | ai-engine `llm/errors.py` |
| Bootstrap API-key auth: SHA-256 digest kept in memory, constant-time comparison, ≥ 32 chars; a wrong key is never downgraded to dev-open; dev-open refused in production | gateway `ApiKeyAuthenticationFilter` |
| Organization ID comes from the authenticated principal only; client `X-Organization-ID` / `X-Internal-Token` headers are ignored; the caller's Authorization is never forwarded | gateway `AiEngineProxy` |
| Allow-listed proxy routes (no generic pass-through), validated path/query values, 1 MiB body limit, JSON only | gateway `AiController` |
| Internal service token required by the ai-engine (verified in real containers) | ai-engine |
| Model output rendered as text, never HTML (XSS test) | web Playground |
| BFF keeps the gateway URL and API key server-side (`server-only` module) | web `lib/gateway.ts` |
| Audit events are append-only for the application role | V3 + checks |

## Remaining risks
| Risk | Severity | Plan |
|---|---|---|
| A single bootstrap API key means a single tenant; no per-user identity, RBAC or key-rotation API | High (multi-user deployments) | OIDC + RBAC + scoped API keys (v0.18). Until then, deploy single-tenant and keep the key secret |
| No rate limiting or spending limits on model calls | Medium | v0.18 (rate limits per key/org) and budget limits using `model_usage` |
| DNS rebinding window between URL validation and connection | Medium | Pin validated IPs per request (custom transport), v0.18 |
| Prompt-injection defences, PII redaction and tool-permission guardrails not built yet (no tools or RAG yet, so limited exposure) | Medium (from v0.4) | `packages/guardrails` alongside v0.4–v0.8 |
| Losing `RAGZ_SECRETS_KEY` makes stored provider keys unrecoverable; no key rotation yet | Medium (ops) | Key versioning + re-encryption command (v0.18) |
| Web has no Content-Security-Policy yet (needs nonces) | Medium | v0.15 |
| Java dependencies not vulnerability-scanned | Medium | Add Dependabot / OWASP dependency-check (next Audit) |
| Health endpoints disclose dependency versions | Low | Restrict details to admins (v0.18) |
| Existing v0.1 Docker volumes don't run the new init script, so `ragz_app` has no login | Low (ops) | Documented one-line fix in .env.example and CHANGELOG |
