# services/api-gateway

Java 21 · Spring Boot 4.1 · Spring Security · Flyway · springdoc-openapi 3.1. This is the enterprise application layer and the only public API entry point. It owns authentication, tenancy and the database schema, and it calls `services/ai-engine` for AI work.

## Run
```bash
# needs PostgreSQL + pgvector (docker compose up postgres) and optionally the ai-engine
mvn spring-boot:run
```
| Endpoint | Access | Purpose |
|---|---|---|
| `GET /api/v1/health` | public | Aggregated health (database **required**, ai-engine optional) → 200 / 503 |
| `GET /actuator/health/liveness`, `/readiness` | public | Kubernetes / Docker probes |
| `GET /v3/api-docs`, `/swagger-ui.html` | public (disable with `RAGZ_API_DOCS_ENABLED=false`) | OpenAPI |
| `GET /api/v1/models`, `POST /api/v1/chat/completions` (SSE), `POST /api/v1/embeddings` | `Authorization: Bearer <RAGZ_API_KEY>` | Model gateway (proxied to ai-engine) |
| `GET/POST /api/v1/providers`, `DELETE /api/v1/providers/{id}`, `GET /api/v1/usage/summary` | API key | Providers and usage |
| everything else | **401** | Deny-by-default |

Auth (v0.2 placeholder until OIDC in v0.18): `RAGZ_API_KEY` (≥ 32 chars). `RAGZ_AUTH_DEV_OPEN=true` lets requests without credentials act as the default organization in development; the app refuses to start with it in production.

Database: runtime connects as `ragz_app` (`RAGZ_DB_USER`/`RAGZ_DB_PASSWORD`); Flyway uses the owner (`RAGZ_DB_MIGRATION_USER`/`RAGZ_DB_MIGRATION_PASSWORD`).

Flyway applies `/database/migrations` at startup (`RAGZ_MIGRATIONS_LOCATION`).

## Test
```bash
mvn verify                                                   # unit + MockMvc security tests (no DB needed)
RAGZ_IT_DB_JDBC_URL=jdbc:postgresql://localhost:5432/ragz_it mvn verify   # + Flyway/Postgres integration test
```
Coverage report: `target/site/jacoco/index.html`.
