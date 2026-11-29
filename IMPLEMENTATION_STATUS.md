# Implementation Status

_Last updated: 2026-11-28 · Current version: **0.4.0** · Previous: 0.3.0_

Legend: ✅ verified by tests that actually ran (locally or in CI) · 🟡 implemented, verification pending · ⬜ not started

## v0.1: Project foundation (✅ complete, verified 2026-11-28)
Monorepo, Next.js / Spring Boot / FastAPI services, PostgreSQL + pgvector, RLS tenant isolation, health endpoints, Docker Compose, CI. Details in CHANGELOG 0.1.0 and 0.1.1.

## v0.2: Universal AI model gateway (✅ complete, verified 2026-11-28)
| Area | Item | Status | Evidence |
|---|---|---|---|
| Provider interface | `LLMProvider` protocol: list models, chat, stream, embed, price | ✅ | `ai_engine/llm/providers/base.py`; exercised by every adapter test |
| Adapters | **Ollama** (native API; capability detection from `/api/show`; `think=false` for thinking models) | ✅ | fake-server tests + **real Ollama with `qwen3:0.6b` / `all-minilm` in CI (6/6)** |
| Adapters | **OpenAI-compatible** (OpenAI, Groq, DeepSeek, OpenRouter, Mistral, xAI, LM Studio, vLLM…) incl. SSE with `include_usage` | ✅ | fake-server tests (JSON, SSE, keep-alives, missing usage, auth errors). No live cloud call (no keys in CI) |
| Discovery | `GET /api/v1/models`: all providers concurrently, per-provider up/down + error code | ✅ | tests + CI smoke |
| Streaming | SSE events `start` / `delta` / `done` / `error` from engine → gateway → web → browser, flushed per chunk | ✅ | engine, gateway (`AiProxyTest`), web (parser + E2E) |
| Fallback | Next model is tried only if a provider fails **before the first token**; invalid requests are never retried; a mid-stream failure ends with an `error` event | ✅ | fake + **real** (missing local model → fallback) |
| Accounting | Per-request usage row: tokens (measured vs estimated), cost (from user prices; local = $0; unknown = null), latency, fallback origin, error type, correlation ID | ✅ | unit + real-Postgres integration tests |
| Costs UI | Cost & Tokens page, per model; flags estimated counts and missing prices | ✅ | E2E |
| Secrets | Provider API keys AES-256-GCM encrypted, bound to org + provider; never returned or logged; hint = last 4 | ✅ | unit (tamper/rebind/key-change) + DB (plaintext absent) + **CI smoke on real containers** |
| SSRF | Provider URLs: http(s) only, no credentials, DNS-resolved; link-local/metadata always blocked; private only when allowed (dev default) | ✅ | 20 URL cases incl. IPv6 + mapped IPv4 |
| Auth | Bootstrap API key (`Authorization: Bearer`, ≥ 32 chars, SHA-256 + constant-time compare); `dev-open` feature flag refused in production | ✅ | `ApiKeyAuthenticationFilterTest`, `AiProxyTest`, smoke |
| Gateway proxy | Allow-listed routes only; org ID from the principal (client value ignored); caller's Authorization never forwarded; 1 MiB body limit; JSON only; URL parts validated | ✅ | `AiProxyTest` (6), `AiProxyEngineDownTest` |
| Least-privilege DB role | `ragz_app` (no superuser, no BYPASSRLS); migrations as owner; readiness reports `rls_enforced` and fails in production if bypassed | ✅ | checks.sql + integration + smoke (`rls_enforced: true` in Docker) |
| Web | Playground (model + fallback picker, system prompt, streaming, stop, usage/cost/latency, fallback badge), Models & Providers (presets, encrypted key entry, optional prices), Cost & Tokens | ✅ | 31 unit + 29 E2E + axe on every page |

**v0.2 acceptance criteria (from the v0.1 plan):**
1. Provider interface + Ollama + OpenAI-compatible adapters ✅
2. `GET /api/v1/models`, `POST /api/v1/chat/completions` (SSE), auth placeholder behind a feature flag ✅
3. Token usage + cost per request in `model_usage` ✅
4. Automatic fallback, tested with simulated **and real** failures ✅
5. API keys encrypted at rest, never returned or logged ✅
6. Playground page with model picker + streaming chat ✅

### Not in v0.2 (tracked, not claimed)
| Item | Planned |
|---|---|
| Native Anthropic / Gemini / Bedrock / Azure adapters (use OpenRouter or an OpenAI-compatible endpoint meanwhile) | v0.2.x / v0.4 |
| Tool/function calling and structured-output passthrough (capabilities are detected, but requests don't forward `tools`/`response_format` yet) | v0.8 |
| Vision input | v0.10 |
| Rate limiting and spending limits | v0.18 |
| Provider health history / circuit breaker | v0.19 |
| Editing a provider (delete + re-add today) | v0.15 |
| Mobile navigation menu; web Content-Security-Policy | v0.15 |

## v0.3: Document ingestion & indexing (✅ complete, verified 2026-11-28)
| Area | Item | Status | Evidence |
|---|---|---|---|
| Upload API | Gateway → engine raw-byte upload: Content-Length required, ≤ 50 MiB (411/413), streamed without buffering; filename and UUID validation | ✅ | `KnowledgeProxyTest` (5), integration tests, CI smoke |
| Type validation | By content: `%PDF-`, ZIP + `word/document.xml`, UTF-8 without NUL; extension mismatch → 415; encrypted or legacy Office files, ZIP bombs and empty files rejected | ✅ | 14 detection unit tests + **CI smoke (fake PDF → 415)** |
| Extraction | PDF (pages), DOCX (headings, tables, defusedxml), HTML (no script or style, heading path), Markdown (heading path, code fences), text; limits on pages and characters | ✅ | unit tests on programmatically generated PDF/DOCX files |
| Chunking | Configurable size/overlap per knowledge base; structure-aware (never crosses sections); paragraph → sentence → word → hard-cut fallback; heading path prefixed to embedded text | ✅ | unit + integration |
| Hashing + dedupe | SHA-256 while streaming; identical content in a knowledge base → `duplicate`, nothing written | ✅ | integration + **CI smoke** |
| Versioning | Same file name → next version; the old version stays searchable until the new one is indexed, then swapped atomically; obsolete jobs cancelled | ✅ | `test_duplicate_and_new_version`, `test_obsolete_version_never_overwrites_newer_one` |
| Async jobs | PostgreSQL queue + in-engine worker; `SKIP LOCKED` claim; progress per stage; bounded retries with exponential backoff; permanent errors fail at once; stale-job recovery | ✅ | `checks.sql` 14–16 + integration (retry → success, retries exhausted, stale recovered, background worker) |
| Embeddings | Batched (32) through the v0.2 gateway, recorded in `model_usage`; 384–1536 dimensions with a partial HNSW index per dimension (ADR-014) | ✅ | integration (fake 384-d) + **real Ollama `all-minilm` (384-d) in CI smoke**; EXPLAIN check uses the index |
| Deletion | Document/knowledge-base delete removes chunks, embeddings, versions, jobs and stored files | ✅ | integration + **CI smoke (0 chunks and 0 files after delete)** |
| Tenant isolation | Every new table has RLS; other organizations get 404 on every route including search and upload | ✅ | `test_tenants_are_isolated`, `checks.sql` |
| Search preview | Cosine top-k on the knowledge base's dimension index | ✅ | integration (correct top hit) + **CI smoke with real embeddings (refund query → refund chunk, 0.668 vs 0.148)** |
| Web | Knowledge Bases (list + create), Document Explorer (drag-and-drop upload with progress, live status, chunk viewer, re-index, delete, search) | ✅ | 5 unit + 12 E2E (desktop + mobile) + axe |

**v0.3 acceptance criteria:** 1 ✅ · 2 ✅ · 3 ✅ · 4 ✅ · 5 ✅ · 6 ✅ · 7 ✅ · 8 ✅ (ADR-014).

### Not in v0.3 (tracked, not claimed)
| Item | Planned |
|---|---|
| OCR for scanned PDFs, images and tables as structured data | v0.10 |
| Changing a knowledge base's embedding model (re-embed everything) | v0.5 |
| Web BFF streams uploads (it currently buffers up to 50 MB per upload) | v0.3.x |
| Per-organization storage quotas and upload rate limits | v0.18 |
| Object storage (S3/MinIO) backend; files are on a local volume today | v0.19 |
| Malware scanning of uploads | v0.18 |
| Connectors (web pages, Drive, GitHub) | v0.12 |

## v0.4: Basic & conversational RAG (✅ complete, verified 2026-11-28)
| Area | Item | Status | Evidence |
|---|---|---|---|
| Chat API | `POST /api/v1/knowledge-bases/{id}/chat`: SSE (`retrieval`, `start`, `delta`, `done`/`error`) or JSON; model fallback and usage accounting reused from v0.2 | ✅ | 12 integration tests + `ChatProxyTest` (4) + **live test with real models** |
| Citations | `[S#]` markers parsed (single, grouped, adjacent, lower case) and checked against retrieved ids; snapshot per citation (document, version, chunk, page, headings, excerpt, score) | ✅ | 6 parser unit tests; integration (`uncited` and unknown ids); **live: `qwen3:0.6b` answered "The daily meal allowance is 60 dollars. [S1]" and S1 was the correct chunk (score 0.566)** |
| Insufficient evidence | Gate in code (no source ≥ `min_score` → fixed answer, **no model call**) + model contract (fixed sentence detected) | ✅ | integration (`model_called: false`, zero model requests) + model-reported case; E2E |
| Follow-ups | Condensed by the chat model into a standalone query (history: 3 exchanges); falls back to the raw message if that fails; history also sent with the answer prompt | ✅ | integration (condense prompt contains the history; final prompt layout system/user/assistant/user); **live: real model condensed "And what about hotels in New York?" and retrieval found the New York hotel chunk** |
| Persistence | Conversations + messages (V5, RLS, same-organization trigger, cascade with the knowledge base); statuses complete / insufficient_evidence / error / cancelled; partial answer kept on stop | ✅ | `checks.sql` 18–20 + integration |
| Untrusted text | Sources delimited and neutralized (case, spacing, full-width variants); system prompt rules (ADR-018) | ✅ (structure) · ⚪ not claimed (model obedience) | `test_documents_are_delimited_data_and_cannot_close_their_source_element` + unit tests |
| Tenant isolation | Chat, conversation read/list/delete, continuing another org's conversation → 404; conversation from another knowledge base → 404 | ✅ | integration |
| Errors | Model failure → `error` event without upstream internals; failed turn persisted; embedding failure during retrieval handled | ✅ | integration |
| Web | AI Chat page: knowledge-base/model pickers, conversation list, streaming, citation chips with passage view, sources panel → Document Explorer (`?doc=`), insufficient-evidence state, stop, follow-ups | ✅ | 4 unit + 10 E2E runs (5 tests × desktop/mobile) + axe; repeated 5× locally with no flakes |

**v0.4 acceptance criteria:** 1 ✅ · 2 ✅ · 3 ✅ · 4 ✅ · 5 ✅ · 6 ✅ (structural defences and tests; see ADR-018 for what is not claimed) · 7 ✅ · 8 ✅.

### Not in v0.4 (tracked, not claimed)
| Item | Planned |
|---|---|
| Faithfulness checking (is each sentence supported by its citation?) and retrieval-quality metrics | v0.7 / v0.17 |
| Hybrid (keyword + vector) retrieval and reranking; today it is vector-only | v0.5 |
| Chat across several knowledge bases at once | v0.6 |
| Renaming conversations, sharing, exporting | v0.15 |
| Token-budget-aware history (it is fixed at 3 exchanges and 4,000 characters per message) | v0.6 |
| Rate limits and spending limits on chat | v0.18 |

## Overall progress
4 of 20 releases verified complete (v0.1–v0.4). Counted by releases, not by estimated effort.

## Next milestone: v0.5 Hybrid retrieval & reranking
Acceptance criteria:
1. Keyword search over chunks (PostgreSQL full-text, `tsvector` + GIN, language-aware) next to vector search.
2. Reciprocal rank fusion of keyword and vector results, with tunable weights per knowledge base.
3. Optional cross-encoder reranking of the fused candidates (local model; off by default when unavailable), with latency reported.
4. Metadata filters (document, file type, date range, headings) applied in SQL, never after the fact.
5. Retrieval strategy selectable per request and per knowledge base (vector / keyword / hybrid / hybrid + rerank); the chat uses it.
6. A small labelled evaluation set in the repo, with Recall@k and MRR reported for each strategy, measured on real embeddings in CI.
7. Changing a knowledge base's embedding model re-embeds its documents (deferred from v0.3).
8. Web: strategy and filter controls in the search preview and the chat.
