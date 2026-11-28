# Performance Report

_Version 0.2.0 · 2026-11-28 · Sandbox: Linux x86_64, 16 vCPU, 7 GB RAM. Loopback, single client, sequential requests; no load testing yet._

## Measured
| Measurement | Method | Result |
|---|---|---|
| ai-engine **gateway overhead**, non-streaming chat | 300 requests through the full app (routing, adapter, accounting, JSON) against an instant fake provider; usage sink in memory | p50 **3.78 ms**, p95 5.50 ms |
| ai-engine gateway overhead, streaming chat (full SSE read) | same | p50 **5.42 ms**, p95 8.07 ms |
| ai-engine `GET /v1/models` (fake provider) | same | p50 3.78 ms, p95 5.62 ms |
| Usage record write | 200 inserts, pooled connection, RLS transaction as `ragz_app`, real Postgres | p50 **1.02 ms**, p95 1.76 ms |
| Usage summary query | 1 call, ~600 rows | 7.1 ms |
| Live LLM test module in CI (6 tests incl. chat, streaming, fallback and embeddings on `qwen3:0.6b`, CPU runner) | pytest wall time | 2.9 s total |
| ai-engine `/health/live` (v0.1 baseline) | 300 requests | p50 1.18 ms |
| ai-engine `/health/ready` (v0.1 baseline, new connection per check) | 100 requests | p50 14.9 ms |

**Interpretation:** the platform adds about 4–6 ms per model call. That's negligible next to LLM generation time (seconds). Usage accounting adds about 1 ms.

## Not measured (and why)
| Item | Reason |
|---|---|
| api-gateway proxy overhead and memory | the gateway builds only in CI; no load test yet |
| Time-to-first-token / tokens per second for real models | depends on hardware and model, and CI CPU runners aren't representative. Planned as a benchmark in `benchmarks/` (v0.17/v0.19) |
| Concurrency / throughput | no load test yet (v0.19) |

## Identified bottlenecks / risks
1. `GET /v1/models` with N Ollama models calls `/api/show` N times on a cold cache (cached for 60 s afterwards). Acceptable for typical local setups (< 30 models).
2. The provider registry reads providers from the database on each request (one small indexed query). Add a short-TTL cache if it shows up in profiles.
3. `/health/ready` still opens a new DB connection per probe; it could use the pool now that one exists.

## Optimization results
- Usage writes use the new connection pool (`psycopg_pool`) instead of per-call connections.
- Provider discovery queries all providers concurrently with a 10 s cap per provider, so one slow provider can't block the list.
