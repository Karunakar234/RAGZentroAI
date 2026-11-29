# Performance Report

_Version 0.4.0 · 2026-11-28 · Sandbox: Linux x86_64, 16 vCPU, 7 GB RAM. Loopback, single client, sequential requests; no load testing yet._

## v0.4 measurements (RAG chat)
| Measurement | Method | Result |
|---|---|---|
| **Platform overhead per chat turn**, first turn (create conversation, store 2 messages, embed query, pgvector top-5, build prompt, stream answer, parse citations) | 40 turns through the full app against an instant fake model and fake embeddings, real PostgreSQL as `ragz_app`, local | p50 **18.2 ms**, p95 24.5 ms |
| Follow-up turn (adds a condensation model call and a history read) | same | p50 **15.1 ms**, p95 18.8 ms |
| Evidence-gate turn (no model call) | same | p50 **13.7 ms**, p95 16.5 ms |
| Real end-to-end in CI (CPU runner, `all-minilm` + `qwen3:0.6b`): ingest 1 doc, 2 chat turns incl. condensation | pytest wall time for the module, alongside the 6 v0.2 live tests | 9.2 s for all 7 live tests |

**Interpretation:** the platform adds about 15–25 ms per turn on top of model time. A follow-up costs one extra model call (condensation), which on real hardware is the dominant extra cost (≈ one short generation). The first-turn figure is the higher one because it creates the conversation row.

**Not measured yet:** time-to-first-token with real models on representative hardware; behaviour with many concurrent chats; retrieval latency at 100k+ chunks (v0.5 load test).

## v0.3 measurements (ingestion)
| Measurement | Method | Result |
|---|---|---|
| Extract + chunk, Markdown | 2.25 MB synthetic file, 4,000 chunks (1000/150), best of 3, local | **64 ms** |
| Extract + chunk, DOCX | 0.39 MB, 1,800 chunks, best of 3 | **43 ms** |
| Extract + chunk, PDF (pypdf) | 0.20 MB, 300 pages, 300 chunks, best of 3 | **145 ms** (~0.5 ms/page) |
| Full pipeline in CI with a real embedding model | 155-byte Markdown → 2 chunks with Ollama `all-minilm` on a CPU runner, through gateway → engine → worker | indexed **≤ 2.1 s** after the upload response (upper bound from log timestamps: detected on the second 2-s poll) |
| Search preview with real embeddings (CI) | 1 query, k=2, HNSW (384-d) | returned correctly; latency not measured |

**Interpretation:** parsing and chunking are not the bottleneck (tens of milliseconds per MB). Ingestion time will be dominated by embedding (one model call per 32 chunks). For a CPU-only local model that is roughly seconds per hundred chunks; this is **not yet measured** and is the next benchmark to add.

**Design choices for scale:** constant memory for uploads in the gateway and ai-engine (streaming + temp file); extraction runs in a thread so the event loop stays responsive; `SKIP LOCKED` lets several workers or replicas share the queue; chunks are written with one `executemany` in the same transaction that swaps versions; the UI polls only while a job is in flight.

### Not measured yet
| Item | Plan |
|---|---|
| Embedding throughput (chunks/s) per model and batch size | benchmark script in `benchmarks/` with a local model (v0.4) |
| Insert throughput and HNSW build cost at 100k+ chunks | load test (v0.5, with hybrid retrieval) |
| Search latency at scale (p50/p95 vs. corpus size) | v0.5 |
| Web BFF memory under concurrent 50 MB uploads (it buffers) | fix by streaming (v0.3.x), then measure |

## v0.2 measurements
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
