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
| everything else | **401** | Deny-by-default until OIDC lands |

Flyway applies `/database/migrations` at startup (`RAGZ_MIGRATIONS_LOCATION`).

## Test
```bash
mvn verify                                                   # unit + MockMvc security tests (no DB needed)
RAGZ_IT_DB_JDBC_URL=jdbc:postgresql://localhost:5432/ragz_it mvn verify   # + Flyway/Postgres integration test
```
Coverage report: `target/site/jacoco/index.html`.
