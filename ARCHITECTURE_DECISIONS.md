# Architecture Decision Records

## ADR-001: Polyglot split, Java for the platform and Python for AI (accepted, v0.1)
**Context:** The spec requires Spring Boot for enterprise services and FastAPI for AI. The Python AI ecosystem (LangGraph, sentence-transformers, RAGAS) has no Java equal; Java/Spring is the owner's core strength and fits auth, tenancy and transactional logic.
**Decision:** `api-gateway` (Spring) is the only public API and owns auth, tenancy and the schema. `ai-engine` (FastAPI) is internal, is called by the gateway with a shared `X-Internal-Token`, and is never exposed to browsers.
**Consequences:** Two runtimes to operate, plus a network hop for AI calls. In return, each concern sits in its strongest ecosystem.

## ADR-002: PostgreSQL + pgvector as the default store (accepted, v0.1)
**Decision:** One Postgres for relational data, vectors (HNSW, cosine) and keyword search (generated `tsvector` + GIN). Qdrant, Neo4j, Redis and Kafka stay optional until a milestone needs them.
**Consequences:** One backup and one security model. Hybrid search can be done in SQL. Very large vector workloads may later need Qdrant (planned adapter).

## ADR-003: Modular monolith; planned services start as modules (accepted, v0.1)
**Decision:** `retrieval-engine`, `ingestion-worker`, `agent-engine` and `evaluation-engine` start as modules inside `ai-engine`. Their folders hold only a README with the target milestone.
**Consequences:** Less operational overhead. Module boundaries are enforced by package structure and tests, and extraction is a later, measured decision.

## ADR-004: Tenant isolation with forced row-level security (accepted, v0.1)
**Decision:** Every tenant table has `organization_id` and a `FORCE ROW LEVEL SECURITY` policy keyed on `current_setting('app.current_org', true)`. A missing setting yields no rows.
**Consequences:** A bug in application code cannot leak cross-tenant rows. The gateway must set `app.current_org` per transaction (v0.18 with auth). Verified by `database/tests/checks.sql`, including a mutation test that disables RLS and confirms the check fails.

## ADR-005: Fixed embedding dimension 768 in V1 (accepted, v0.1; revisit in v0.3)
**Decision:** `document_chunks.embedding` is `vector(768)` (nomic-embed-text) because HNSW indexes need a fixed dimension. `knowledge_bases.embedding_dimensions` is constrained to 768 for now.
**Consequences:** Other embedding sizes need a per-dimension table or partition. This will be designed in v0.3 with the embedding management module.

## ADR-006: Backend-for-frontend in Next.js (accepted, v0.1)
**Decision:** The browser only calls the web app's own `/api/*` routes, which call the gateway server-side.
**Consequences:** No CORS exposure, internal hostnames stay private, and auth tokens can be kept in httpOnly cookies later. The gateway still has a strict CORS allow-list for direct API clients.

## ADR-007: Hand-written shadcn/ui-style components (accepted, v0.1)
**Context:** The shadcn CLI fetches components from its registry at install time.
**Decision:** v0.1 includes small Button/Card/Badge components written in the shadcn convention (cva + tailwind-merge). The shadcn CLI can be adopted later without API changes.

## ADR-008: Versions pinned at v0.1 (v0.2 adds cryptography 50, psycopg-pool 3.3, server-only)
Next.js 16.4.6 · React 19.3 · Tailwind 4.3 · TanStack Query 5.108 · Spring Boot 4.1.1 · springdoc 3.1.1 · Java 21 · FastAPI 0.165 · Pydantic 2 · psycopg 3.3 · PostgreSQL 16 + pgvector. Spring Boot 3.5 was rejected because its open-source support ended on 2026-06-30. Lockfiles: `apps/web/package-lock.json`, `services/ai-engine/uv.lock`, and Maven via the Spring Boot BOM.

## ADR-009: Least-privilege application database role (accepted, v0.2)
**Context:** Integration tests showed that a superuser connection ignores RLS even with `FORCE ROW LEVEL SECURITY`, and the official Postgres image makes `POSTGRES_USER` a superuser.
**Decision:** Migrations run as the schema owner. Services connect as `ragz_app` (NOSUPERUSER, NOBYPASSRLS, NOCREATEDB, NOCREATEROLE), created NOLOGIN by V3 and given a password by deployment (Docker init script). Default privileges cover future tables. Audit events are append-only. The ai-engine readiness check reports `rls_enforced` and fails in production when it is false.
**Consequences:** Two sets of DB credentials to manage. In return, tenant isolation no longer depends on application code being correct.

## ADR-010: Fallback only before the first token (accepted, v0.2)
**Decision:** The router tries the next model only when a provider fails before producing output. After the first token, a failure ends the stream with an `error` event (`partial: true`). Invalid requests (HTTP 400/413/422) are never retried on other models.
**Consequences:** Users never see two different models' answers spliced together. A long answer that breaks midway must be retried by the user.

## ADR-011: Provider secrets encrypted in the database (accepted, v0.2)
**Decision:** AES-256-GCM with a 96-bit random nonce and AAD = organization + provider name. The master key is `RAGZ_SECRETS_KEY` (env; a secret manager in production). Plaintext exists only in memory for the duration of a request.
**Consequences:** A database leak alone does not expose keys. Losing the master key means re-entering provider keys; key versioning and rotation are planned for v0.18.

## ADR-012: Bootstrap API key until OIDC (accepted, v0.2)
**Decision:** One API key (`RAGZ_API_KEY`) maps to the default organization. The web BFF holds it server-side. The `dev-open` flag (development only) lets local setups run without a key.
**Consequences:** Single-tenant only until v0.18. The principal type (`TenantPrincipal`) and the org propagation path are already in place, so OIDC slots in without changing the proxy or the ai-engine.

## ADR-013: Custom SSE event protocol (accepted, v0.2)
**Decision:** Streaming uses named events `start` (chosen model, fallback attempts), `delta` (text), `done` (usage, cost, latency) and `error` (code, partial flag), not the raw OpenAI chunk format.
**Consequences:** The UI gets fallback and accounting information it needs without parsing provider-specific chunks. An OpenAI-compatible facade for third-party SDKs can be added later as a separate route.
