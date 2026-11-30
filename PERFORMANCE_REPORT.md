# Performance Report

_Version 0.17.0 · 2026-11-30 · Sandbox: Linux x86_64, 16 vCPU, 7 GB RAM. Loopback, single client, sequential requests; no load testing yet._

## v0.17 measurements (evaluation, `qwen3:0.6b` + `all-minilm` on the CI CPU runner, one experiment)
| Experiment | Pairs | Wall time | Mean latency per answer |
|---|---|---|---|
| 4 questions × 2 configurations, judged by the same model | 8 | 5.5 s | vector k=2: 531.5 ms · hybrid k=4: 339.0 ms |

These are single runs, not percentiles. The previous CI run of the same test measured 7.9 s, with 784.0 ms and 449.5 ms per answer. Wall time includes the judge calls. Each pair adds one result row; this was not measured separately. The permutation test enumerates at most 2^16 sign patterns per metric (exact up to 16 questions); above that it uses 20,000 seeded rounds. Its cost was not benchmarked separately.

## v0.16 measurements (workflows, `qwen3:0.6b` + `all-minilm` on the CI CPU runner, one run each)
| Template | Nodes | Wall time |
|---|---|---|
| Document Q&A (retrieve → answer → output) | 4 | 892 ms |
| Triage with approval (incl. pause, decision and resume) | 6 | 1232 ms |

Single runs, not percentiles. An earlier CI run measured 607 ms and 1156 ms, which shows how much one run varies on a shared runner. Each step adds one row write before the next node starts; this overhead was not measured separately.

## v0.15 measurements (web, local production build, 30 sequential requests after 3 warm-ups)
| Page (rendered per request with a CSP nonce) | p50 | p95 |
|---|---|---|
| `/` | 11.6 ms | 16.3 ms |
| `/agents` | 9.5 ms | 13.2 ms |
| `/prompts` | 9.5 ms | 13.6 ms |

The cost of turning Cache Components off. The same pages were not measured as static files, so no before/after ratio is claimed. API-key lookups add one indexed query per request at most every 30 s per key (cached), plus a `last_used_at` update at most once a minute.

## v0.14 measurements (multi-agent, `qwen3:0.6b` on the CI CPU runner, 3 two-part questions, 6 facts)
| Run | Single agent: facts / model calls / time | Team: facts / model calls / time | Note |
|---|---|---|---|
| 46364113435 (first version) | 2/6 · 11 · 27.3 s | 0/6 · 26 · 53.9 s | planner gave steps to an analyst with no tables and copied role descriptions as tasks |
| 46366021315 (roles gated, steps must be about the task) | 2/6 · 12 · 27.5 s | **3/6** · 19 · 40.3 s | planner kept only one part of the question in 2 of 3 plans; the verifier sent back 1 claim |

Overhead: one planning call plus one answer call for the supervisor, and one agent loop per step. Three questions are too few to call either approach better; the table records what happened.

## v0.13 measurements (memory)
| Measurement | Result |
|---|---|
| Chat turn including memory extraction (`qwen3:0.6b`, CI CPU runner, p50 of 3) | 1266 ms (run 46353359021), 2471 ms (run 46354122131) |
| Extra model calls | none for messages without first-person words; one per turn otherwise; one summary call per 6 user messages |
| Recall | one embedding call plus scoring of at most 500 active memories in Python |

## v0.12 measurements (connectors and MCP)
| Measurement | Result |
|---|---|
| Connect to the SDK fixture server over stdio and list its tools (CI CPU runner, includes Python start-up) | 1012 ms (run 46345483492), 803 ms (run 46346342246) |
| MCP tool call | one process per call over stdio (start-up dominates); not timed separately |
| Agent with `qwen3:0.6b`, 3 order questions | right tool 0/3 → **3/3** after the prompt change; expected value in the answer 0/3 → 1/3 |
| Whole live job (14 tests incl. all benchmarks) | 6 min 33 s (run 46346342246) |

The text-to-SQL benchmark ran again in both runs: SQL correct 6/8 both times, answers 2/8 both times, plain RAG 1/8 and 0/8 (run-to-run variance of the 0.6B model).

Known costs: a stdio MCP server is started per call (simple and isolated, but ~1 s on a CI runner); keeping it alive per run is tracked for v0.19. The web crawler is sequential with a polite delay (default 0.5 s per request).

## v0.11 measurements (structured data)
| Measurement | Result |
|---|---|
| Question → SQL (model call) → sandbox result, `qwen3:0.6b` on a CI CPU runner, 8 questions | p50 **847 ms**, max 1596 ms (run 46320283046); 997 ms / 2217 ms (run 46321387135, same code); 1173 ms / 1830 ms (run 46319346080) |
| Sandbox execution alone (load 60 + 8 rows into SQLite and run) | reported per query as `elapsed_ms`: 0 ms in the live log (sub-millisecond) |
| A 4-way cartesian join over 400 rows | stopped by the deadline (the test uses 0.2 s) |
| Whole live job (13 tests incl. all benchmarks) | 7 min 10 s (run 46319346080) |

**Answer quality (8 text-to-SQL questions):** SQL correct **6/8** in all three runs; chat answers correct 2/8 → **3/8 and 4/8** (two runs of the same code) after labelling query results with their question and adding `column = value` lines for one-row results; plain RAG over the same rows 1/8, 2/8 and 1/8. The limit is the 0.6B answering model, not the SQL path.

Known cost: each query loads the in-scope allow-listed rows into SQLite (fine within the 100,000-row upload limit; large snapshots would need a cached per-version database, v0.19).

## v0.10 measurements (multimodal ingestion)
| Measurement (local sandbox, single thread, medians of 5) | Result |
|---|---|
| Render one scanned PDF page at 200 dpi (`pdftoppm`, sandboxed) | **139 ms** |
| Clean/re-encode that page image (Pillow, 1700×2200) | **80 ms** |
| OCR that page (Tesseract, sandboxed, TSV) | **218 ms** |
| OCR a 1200×400 sign image, including cleaning | **120 ms** |
| Image description (`moondream` on a CI CPU runner) | not measured separately; the whole live job (12 tests) took 6 min 43 s |

**Answer quality (CI run 46311661743, real Tesseract + `all-minilm` + `moondream` + `qwen3:0.6b`, 6 questions answerable only from a scan, a table or an image):** multimodal **6/6 retrieved, 6/6 answered**; text only (OCR off, no vision model) **2/6 and 2/6** — the two table questions, which work either way because tables are text.

## v0.9 measurements (graph retrieval)
| Measurement | Result |
|---|---|
| Search latency on the 12-document graph benchmark, local, real PostgreSQL, fake instant embeddings (32 queries each) | hybrid p50 **9.6 ms** / p95 11.7 ms; graph p50 **14.1 ms** / p95 19.5 ms (+4.5 ms for linking, a two-hop walk and the chunk fetch) |
| Building 5 topic summaries (instant fake model) | 48 ms of platform time; real cost is one model call per community |
| Extraction during indexing (CI, `qwen3:0.6b` on CPU) | not measured separately yet; it is one model call per passage (the whole live job, 11 tests including this benchmark, took 6 min 6 s) |

**Retrieval quality (CI, real `all-minilm` embeddings), second-hop document in the top 5 for 12 two-hop questions:** hybrid **0/12**, graph with `qwen3:0.6b`-extracted facts **6/12 and 4/12** (two runs), graph with gold facts **12/12**. Extraction quality, not the walk, is the limit with a 0.6B model.

## v0.8 measurements (agent runs)
| Measurement | Result |
|---|---|
| Platform overhead per run: 2 searches + answer, real PostgreSQL, instant fake model (25 runs, local) | p50 **34.1 ms**, p95 **42.0 ms** (3 model calls, 2 retrievals, 4 step rows, usage updates) |
| Real run in CI (`qwen3:0.6b` + `all-minilm`, CPU runner, two-part question) | **5.5–7.0 s** end to end in two runs; 3 model calls, 1,376 tokens, 1 search |
| Bound per run | ≤ `max_model_calls` (default 10) model calls; every step persists one row and updates the run's usage |

**Interpretation:** the agent's own overhead is small next to model time. Each step is a full model call, so agent runs cost several times a chat turn; budgets cap this.

## v0.7 measurements (corrective pipeline)
| Measurement | Result |
|---|---|
| Average chat turn, real models on a CI CPU runner (`qwen3:0.6b`, 200 output tokens max, 16 questions) | baseline **1.8–2.0 s**, corrective **2.0–2.1 s** (two runs): about +0.1–0.2 s per turn |
| Fast path (strong evidence) | 0 extra model calls (asserted in integration tests) |
| Worst case per turn | condensation + planner + 1 grading call per 8 passages + 2 rewrites × 2 retries + generation + 1 verifier call, bounded in code |
| Lexical verification | no model call; runs over the answer once |

**Interpretation:** on this question set the corrective steps mostly took the fast path, so their average cost was small. Questions without evidence now pay one rewrite call before "insufficient evidence"; set `corrective: "off"` to avoid it.

## v0.6 measurements (routing overhead)
Local, full app on real PostgreSQL, instant fake models (so this is **platform overhead only**, without model time). 27 measured turns each, as p50 / p95:

| Turn | routing off | routing auto | routing expand |
|---|---|---|---|
| Simple question | 18.6 / 23.3 ms | 20.7 / 25.0 ms (rules only, no model call) | |
| Two-part question (2 sub-questions, 1 rephrasing in expand) | 22.3 / 47.1 ms | 28.7 / 45.4 ms (planner call + 3 searches) | 26.0 / 36.2 ms (4 searches) |

**Interpretation:**
- Rules cost about 2 ms.
- Decomposition adds about 6 ms of platform work plus **one model call** (the planner). With real models that call dominates: roughly one short generation.
- Searches for sub-questions and rephrasings run concurrently, so 3–4 searches cost far less than 3–4× one search.
- Live CI: the 8 live tests took 104 s on a CPU runner, including the routing evaluation (28 questions × 3 modes, with real planner calls).

## v0.5 measurements (retrieval at scale)
**Setup:** local PostgreSQL 16 with pgvector 0.6.0. Two tenants, each with one knowledge base of **25,000 chunks** (50,000 in total): 120 words per chunk and random 384-dimension vectors. Queries go through the real `RetrievalStore` as `ragz_app` (RLS on), top 20, 55 measured queries each after 5 warm-ups.

| Query | Before fix / default | After |
|---|---|---|
| Vector top-20 (HNSW) | p50 4.6 ms, **only 17 of 20 hits returned** | p50 **12.1 ms**, p95 14.3 ms, 20 of 20 hits (HNSW search widened, see below) |
| Vector + metadata filter | p50 16.6 ms | p50 15.9 ms |
| Keyword top-20, default (GIN not usable under RLS; scans the knowledge base's 25k chunks) | p50 **139 ms**, p95 172 ms | unchanged by default |
| Keyword top-20 with `scripts/enable-fulltext-index-under-rls.sql` (GIN index used) | | p50 **29.5–33.9 ms**, p95 41–43 ms (about 4× faster) |
| Hybrid = embed + vector + keyword | | ≈ sum of the two queries plus embedding time (the queries run one after the other) |

**Findings fixed in this iteration:**
- **PERF-001 (recall bug, found by this benchmark):** the HNSW index is shared by every knowledge base with the same dimension. pgvector applies tenant and knowledge-base conditions after the graph walk, and its default walk (`ef_search` 40) returned only 17 of 20 requested results when two knowledge bases share the index.
- The search now always widens the walk to max(100, 10 × limit), capped at 1,000, and to 400 when metadata filters are set. Cost: +7.5 ms p50 at 50k chunks, in exchange for complete results.
- Measured and fixed. Iterative scans in pgvector ≥ 0.8 are the long-term fix (v0.19).

**Findings documented, not changed by default:**
- **PERF-002:** keyword search is the slowest step under RLS (139 ms at 25k chunks per knowledge base) because `@@` is not LEAKPROOF (ADR-019). Run the optional script for about 4× faster keyword search.

**Not measured:** larger corpora (≥ 1M chunks), concurrency, and how embedding latency adds to the hybrid total with real models.

## v0.5 retrieval quality (CI, real embeddings)
See IMPLEMENTATION_STATUS (v0.5). In short: hybrid = vector = 1.000 MRR on the 20-question set, keyword 0.925, hybrid with a `qwen3:0.6b` judge 0.842 / 0.900 (two runs; the judge is not deterministic). The set is too easy to separate the strategies, which is a tracked follow-up.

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
