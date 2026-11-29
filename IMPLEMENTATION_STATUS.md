# Implementation Status

_Last updated: 2026-11-29 · Current version: **0.7.0** · Previous: 0.6.0_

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

## v0.5: Hybrid retrieval & reranking (✅ complete, verified 2026-11-28)
| Area | Item | Status | Evidence |
|---|---|---|---|
| Keyword search | Language-aware weighted `search_tsv` (headings A, body B), OR-of-lexemes query, `ts_rank_cd`, term coverage; codes like `GP-4021` / `v2.5` kept | ✅ | `checks.sql` 2 and 21; integration (stemming finds "refunded" → "refund"; headings outrank body; stop-words-only → no results) |
| Fusion | Reciprocal rank fusion with per-knowledge-base and per-request weights; a weight of 0 skips that side | ✅ | unit (RRF math, weights) + integration (exact fused score asserted) |
| Reranking | `api` (cross-encoder `/rerank`) and `llm` (judge); top 10 reordered; failures keep fused order and report `rerank_error`; usage accounted | ✅ | integration with a fake cross-encoder server (order, request, usage row) and a scripted judge (reorder + bad-output fallback); provider without rerank → `rerank_unsupported`; **live judge with `qwen3:0.6b` measured (see below)** |
| Filters | Document ids, file types, upload date range, heading substring (LIKE-escaped), applied in SQL for all strategies | ✅ | unit (parameterized SQL) + integration for each filter and each strategy |
| Strategy selection | Per knowledge base (default) and per request, in search and chat | ✅ | integration + E2E |
| Evaluation | `benchmarks/retrieval`: 5 documents, 20 labelled questions; Recall@1/3/5 + MRR for every strategy with real `all-minilm` in CI | ✅ (measured) · ⚠️ set too easy (see below) | `test_retrieval_eval_live.py` output in CI run 46215117585 |
| Re-embedding | Changing the embedding model (dimension probed again) or the keyword language re-indexes every document | ✅ | integration (384 → 768: all chunks re-embedded, search works; english → simple: stemming gone) |
| Web | Search preview (strategy, filters, why-it-matched, timings), retrieval settings panel with re-index confirmation, chat retrieval controls, language on create | ✅ | 2 unit + 6 new E2E runs (3 tests × 2 projects) + axe |

**Measured retrieval quality (CI, real `all-minilm` embeddings, 19 chunks, 20 questions):**

| Strategy | R@1 | R@3 | R@5 | MRR | lexical MRR | paraphrase MRR |
|---|---|---|---|---|---|---|
| vector | 1.00 | 1.00 | 1.00 | 1.000 | 1.000 | 1.000 |
| keyword | 0.85 | 1.00 | 1.00 | 0.925 | 1.000 | 0.864 |
| hybrid | 1.00 | 1.00 | 1.00 | 1.000 | 1.000 | 1.000 |
| hybrid + rerank (judge `qwen3:0.6b`), run 1 | 0.70 | 1.00 | 1.00 | 0.842 | 0.815 | 0.864 (3 of 20 judge replies unparseable) |
| hybrid + rerank (judge `qwen3:0.6b`), run 2 | 0.80 | 1.00 | 1.00 | 0.900 | 0.889 | 0.909 (1 of 20 unparseable) |

**What this shows, and what it doesn't:**
- The set is too small and too easy to show hybrid's advantage: vector search is already perfect on it.
- Hybrid matched the best single strategy and did not lose anything.
- Keyword search alone is weaker on paraphrases, as expected.
- A 0.6B chat-model judge **hurts** ranking, and its effect varies from run to run (MRR 0.842 and 0.900 in two CI runs), so reranking stays opt-in (ADR-020).
- A harder, larger set (many similar chunks, exact identifiers, multilingual) is needed to tune the weights. It is tracked for the v0.17 evaluation studio.

**v0.5 acceptance criteria:**
1. ✅
2. ✅
3. ✅ The reranker is optional with latency reported. It is not "local by default": no local cross-encoder is bundled (ADR-020).
4. ✅
5. ✅
6. ✅ Reported and measured; the set saturates, as noted above.
7. ✅
8. ✅

### Not in v0.5 (tracked, not claimed)
| Item | Planned |
|---|---|
| Harder, larger labelled evaluation set; weight tuning from it | v0.17 |
| GIN index under RLS without the optional superuser script (e.g. a dedicated search role) | v0.19 (performance) |
| Bundled local cross-encoder (only if a measured quality gain justifies the dependency) | revisit with the v0.17 data |
| Parent/child chunk retrieval, contextual compression | v0.6–v0.7 |
| HNSW iterative scans for filtered vector search (pgvector ≥ 0.8; today `ef_search` is widened when filters are set) | v0.19 |

## v0.6: Intelligent query routing (✅ complete, verified 2026-11-28)
| Area | Item | Status | Evidence |
|---|---|---|---|
| Query analysis | Rules: chitchat / lookup / multi-part / comparison, identifiers, sub-question splitting, comparison entities | ✅ | 12 intent cases + identifier/part/entity unit tests |
| Rewriting & decomposition | Model planner (JSON, validated, bounded, de-duplicated) with rule fallback; `expand` adds rephrasings | ✅ | unit (parser bounds) + integration (model decomposition, unusable output, HTTP 500 from the planner, rewrite-only evidence found) + **live with `qwen3:0.6b`** |
| Multi-query retrieval | All queries × knowledge bases run concurrently (≤ 24), fused by RRF; best evidence kept per chunk | ✅ | unit (`fuse_lists`) + integration |
| Strategy auto-selection | Identifiers → keyword-weighted hybrid (unless the request fixes a strategy), with the reason shown | ✅ | integration (no model call) |
| Multi-knowledge-base chat | Up to 4 extra knowledge bases (same organization only), sources and citations name their knowledge base | ✅ | integration (other-organization knowledge base → 404) + E2E |
| Token budgets | History and context budgets; context trimmed together with citations | ✅ | unit + integration (budget 0 → no history; prompt sources = event sources) |
| Graceful degradation | Planner errors, garbage output or no planner model → rules; chitchat → fixed reply | ✅ | integration |
| Plan visibility | `retrieval.plan` in SSE, stored per message (V7), search preview, web plan panel | ✅ | `checks.sql` + integration + E2E |
| Evaluation | 8 multi-evidence questions; routing off/auto/expand measured on real embeddings in CI | ✅ measured · ⚠️ no measurable gain on this small set | CI run 46221590152 |

**Measured (CI, real `all-minilm`, planner `qwen3:0.6b`, hybrid retrieval, 19 chunks):**

| Routing | Single-question MRR (20) | Multi-evidence coverage@7 (8) | All parts found |
|---|---|---|---|
| off | 1.000 | 1.000 | 8/8 |
| auto | 1.000 | 1.000 | 8/8 (every multi-part plan came from the model) |
| expand | 0.975 | 1.000 | 8/8 (some plans fell back to rules: the model output was unusable) |

**What this shows:**
- At 19 chunks with 7 passages kept, plain hybrid already finds every part, so routing cannot show a gain here.
- `expand` cost a little ranking quality.
- These numbers do **not** show that routing helps. They show that it doesn't break retrieval and that the fallbacks work with a real small model.
- A larger corpus with distractors is the prerequisite for tuning (v0.17).

**v0.6 acceptance criteria:**
1. ✅ Questions are classified by cheap rules, with a model only for complex ones, as the plan's stated policy says.
2. ✅
3. ✅
4. ✅
5. ✅
6. ✅
7. ✅ Measured; no gain on this set, as reported above.
8. ✅

### Not in v0.6 (tracked, not claimed)
| Item | Planned |
|---|---|
| A corpus large enough to show (or refute) routing gains; per-intent tuning | v0.17 |
| "Out of scope" intent before retrieval (today the evidence gate handles it after retrieval) | v0.7 |
| Model-context-aware budgets (derive budgets from each model's context length) | v0.7 |
| HyDE (hypothetical answer embeddings) and step-back prompting | v0.7 |

## v0.7: Corrective & adaptive RAG (✅ complete, verified 2026-11-29)
| Area | Item | Status | Evidence |
|---|---|---|---|
| Relevance grading | Score-first, model for borderline, drop only when confident, verdict per source | ✅ | unit (thresholds, flag parsing) + integration (fast path with zero grader calls; borderline graded, irrelevant passage dropped with reason) |
| Corrective retries | Rewrite + re-retrieve, 0–2 attempts, rewrite results need model confirmation | ✅ | integration (retry finds evidence; unconfirmed results rejected; bound respected; `max_retries` 0) |
| Sufficiency | Coverage per sub-question from per-query evidence; uncovered parts named in the prompt | ✅ | integration |
| Verification | Lexical per-sentence support, uncited-claim detection, optional model re-check, stored with the answer | ✅ | unit (splitting, support math, unknown ids) + integration (supported, unsupported, uncited; model re-check; off) |
| Web fallback | SearXNG, opt-in on server and request, SSRF-guarded, labelled `W#` sources, `used_web` | ✅ | unit (filtering, private/metadata blocking, errors) + integration (off by default, server required, labelled prompt and citations) |
| Adaptive depth | Fast path without model calls when evidence is strong; trace with model calls and timing | ✅ | integration |
| Evaluation | Answer-level, with distractors, baseline vs corrective, real models in CI | ✅ measured · ⚠️ difference within noise | CI runs 46225821785 (run 1) and 46226195069 (run 2) |
| Web UI | Options, checks line, unsupported statements, web banner, safe outbound links | ✅ | 3 unit + 2 E2E runs + axe |

**Measured: answer correctness (CI, `qwen3:0.6b` + `all-minilm`, 9 documents including 4 distractors, 12 answerable and 4 out-of-scope questions):**

| Mode | Correct | Wrong (distractor value) | Declined | Out-of-scope declined | Avg time per turn |
|---|---|---|---|---|---|
| baseline, run 1 | 5/12 | 1 | 6 | 4/4 | 2.0 s |
| corrective, run 1 | 6/12 | 0 | 5 | 4/4 | 2.1 s |
| baseline, run 2 | 4/12 | 1 | 6 (all by the model, 0 by the evidence gate) | 4/4 | 1.8 s |
| corrective, run 2 | 5/12 | 1 | 6 (all by the model) | 4/4 | 2.0 s |

**What this shows:**
- Corrective was one answer better in both runs, but with 12 questions and a non-deterministic 0.6B model that is **not** a demonstrated improvement.
- With this model the answer model, not retrieval, is the bottleneck: it declined questions whose evidence was in its prompt.
- A larger set and a stronger model are needed before claiming accuracy gains (v0.17).

**v0.7 acceptance criteria:**
1. ✅
2. ✅
3. ✅
4. ✅ Flagging, not regeneration (ADR-022).
5. ✅
6. ✅
7. ✅ Measured; not a significant difference.
8. ✅

### Not in v0.7 (tracked, not claimed)
| Item | Planned |
|---|---|
| Regenerating answers whose claims fail verification (needs buffered answers and a UI for revisions) | v0.8+ |
| Grading each sub-question's passages separately (today grading uses the whole question) | v0.8 |
| Model-context-aware budgets; HyDE / step-back prompting | v0.8 |
| Bigger evaluation set, stronger models, significance testing | v0.17 |

## Overall progress
7 of 20 releases verified complete (v0.1–v0.7). Counted by releases, not by estimated effort.

## Next milestone: v0.8 Agentic RAG
Acceptance criteria:
1. A tool-using retrieval agent (ReAct-style loop) whose tools are read-only and allow-listed: search a knowledge base (any strategy), read a document's chunks, list documents, and the v0.7 web search when enabled.
2. Hard budgets per run, enforced in code: maximum steps, model calls, tokens, cost and wall time; the run stops with a clear reason when a budget is hit.
3. Loop prevention: repeated identical tool calls are detected and refused; the agent must make progress or stop.
4. Execution history: every run, step, tool call (input and output summary), model call, cost and outcome is stored (RLS) and viewable.
5. Tool permissions are code-enforced; any future tool with side effects requires human approval (approval gate in place, even if no such tool ships in v0.8).
6. Tool outputs are untrusted: they cannot change the agent's instructions or permissions (prompt-injection tests with hostile documents and hostile tool outputs).
7. The final answer keeps v0.4–v0.7 guarantees: citations, insufficient-evidence behaviour and verification.
8. Web: Agent runs page (start a run, live steps, budgets used, history list); live CI test with a real model completing a multi-step question.
