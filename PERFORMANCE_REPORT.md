# Performance Report

_Version 0.1.0 · 2026-11-27 · Sandbox: Linux x86_64, 16 vCPU, 7 GB RAM. Local loopback measurements, single client, no load testing yet._

## Measured
| Measurement | Method | Result |
|---|---|---|
| ai-engine `GET /health/live` | 300 sequential requests (httpx) | p50 **1.18 ms**, p95 1.56 ms, max 2.54 ms |
| ai-engine `GET /health/ready` (real Postgres, Ollama absent) | 100 sequential requests | p50 **14.9 ms**, p95 21.9 ms, max 27.2 ms |
| ai-engine memory | RSS of the uvicorn process after the runs above | **≈ 82 MB** |
| web home page (`/`, prerendered) | curl, warm | **43 ms** total |
| web production build | `next build` | compiled in 6.8 s (cold) |

## Not measured (and why)
| Item | Reason |
|---|---|
| api-gateway latency distribution and memory | builds only in CI; no load test yet. Single CI observation: database probe 3 ms, ai-engine probe 32 ms (one sample each, not a benchmark) |
| Retrieval latency, AI response latency | no retrieval or LLM features in v0.1 |
| Docker image sizes, cold start | images build in CI but sizes/startup were not recorded yet |

## Identified bottlenecks
1. **`/health/ready` opens a new PostgreSQL connection on every call** (~13 ms of the 15 ms). Acceptable for probes; introduce a psycopg connection pool in v0.3, when the engine starts doing real database work.
2. Health checks already run in parallel (asyncio.gather / virtual threads), so total time ≈ the slowest dependency rather than the sum.

## Optimization results
None this iteration (baseline only). Future changes will be compared against these numbers.
