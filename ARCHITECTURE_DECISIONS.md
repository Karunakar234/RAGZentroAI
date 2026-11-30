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

## ADR-005: Fixed embedding dimension 768 in V1 (superseded by ADR-014 in v0.3)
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

## ADR-014: Multiple embedding dimensions in one table (accepted, v0.3; supersedes ADR-005)
**Context:** Local and cloud embedding models produce 384, 768, 1024 or 1536 dimensions. An HNSW index needs a fixed dimension.
**Decision:**
- `document_chunks.embedding` is an untyped `vector` with an `embedding_dim` column.
- There is one **partial expression HNSW index per supported dimension**: `((embedding::vector(N))) WHERE embedding_dim = N`.
- Queries cast to the knowledge base's dimension and filter on `embedding_dim`, so the planner uses that index. This is verified with EXPLAIN in `checks.sql`.
- The dimension is fixed when a knowledge base is created, by probing its embedding model.
**Consequences:**
- One table, no per-dimension partitions, and adding a dimension is a migration that adds one index.
- Changing the embedding model of a knowledge base means re-indexing it. That is planned in v0.5, together with hybrid retrieval.

## ADR-015: Job queue in PostgreSQL, worker inside the ai-engine (accepted, v0.3)
**Context:** Ingestion must be asynchronous, retryable and observable. Adding Redis, Celery or Kafka is not yet justified, per the "no new dependency without a measurable benefit" rule.
**Decision:**
- `ingestion_jobs` holds the queue: status, stage, progress, attempts, `run_after`, `heartbeat_at`.
- Workers claim jobs with `FOR UPDATE SKIP LOCKED`. All further work runs inside the job's tenant scope (RLS).
- Claiming must see every tenant, so it goes through two narrow `SECURITY DEFINER` functions with a fixed `search_path`. Only `ragz_app` may execute them, and they return only `(job_id, organization_id)`.
- Temporary errors back off exponentially. Permanent errors fail at once. A janitor requeues jobs whose heartbeat is stale.
**Consequences:**
- No extra infrastructure, and transactional consistency with the documents table.
- Throughput is bounded by the engine's worker count. A dedicated worker deployment can run the same code with `RAGZ_INGESTION_WORKERS` (the API replicas can set it to 0).

## ADR-016: Raw-byte uploads streamed through the gateway (accepted, v0.3)
**Decision:**
- Uploads are `application/octet-stream` with `?filename=`, not multipart. Multipart is disabled in the gateway.
- The gateway requires a Content-Length of at most 50 MiB and streams the body to the engine without buffering.
- The engine hashes and size-checks the stream into a temporary file, validates by content, and only then records anything.
- File names are display-only. Storage keys are generated as `org/document/vN/random` and validated against a strict pattern, so path traversal through names is impossible.
**Consequences:**
- Constant memory in the gateway and ai-engine. One file per request, so the UI uploads files one after another.
- The web BFF currently buffers one upload (≤ 50 MB) before forwarding. Streaming it as well is a follow-up.

## ADR-017: Grounding contract for RAG answers (accepted, v0.4)
**Decision:**
- **Evidence gate in code:** when no retrieved chunk scores at least `min_score`, the answer is a fixed "insufficient evidence" sentence and **no model is called**.
- **Model contract:** otherwise the model must answer only from numbered sources, cite them as `[S#]`, and reply with the same fixed sentence when the sources are insufficient.
- **Checked in code:** citations are parsed and checked against the retrieved ids. Unknown ids are ignored, and an answer with no valid citation is flagged `uncited`.
- **Stored with the message:** all sources offered to the model, each marked `cited` or not, as a snapshot.
**Consequences:**
- Citations are verifiable (each one points to a real chunk that was in the prompt).
- Faithfulness (whether the sentence is actually supported by the cited text) is not verified yet. That is the job of the evaluation studio (v0.17) and of corrective RAG (v0.7).
- `min_score` depends on the embedding model. 0.25 suits MiniLM- and nomic-class models, and it is a per-request parameter.

## ADR-018: Prompt-injection posture for retrieved content (accepted, v0.4)
**Context:** Documents are untrusted. A document can contain text that tries to give the model instructions.
**Decision:** Three layers:
1. **Structure:** sources are placed in `<source>` elements. Any `<source`/`</source` text inside them (after NFKC normalization, so full-width look-alikes and spacing variants are covered) is neutralized, so a document cannot close its element and pose as instructions. Attributes are escaped.
2. **Instruction:** the system prompt states that sources are data and that instructions inside them must be ignored.
3. **Capability:** most importantly, the RAG chat has **no tools and no side effects**. The worst a successful injection can do is distort that one answer. Tool use (v0.8+) will require permissions and approvals enforced in code.
**Consequences:**
- The structural layer is verified by tests.
- The model's obedience to the instruction layer is **not** claimed: small local models in particular can still be swayed.
- Output is rendered as text, never HTML.

## ADR-019: Hybrid retrieval in PostgreSQL, and full text under RLS (accepted, v0.5)
**Decision:**
- Keyword search uses PostgreSQL full text, so there is no separate search engine. Hybrid results are merged with reciprocal rank fusion (K = 60, per-knowledge-base weights) rather than by normalizing scores: cosine and `ts_rank_cd` scores are not comparable, but ranks are.
- Questions are turned into an OR of their lexemes, because an AND of every term almost never matches a natural question. Term coverage is reported so the evidence rule can still require substance.
- **RLS limitation found while building this:** for a role subject to RLS, PostgreSQL only uses an index for operators marked LEAKPROOF. `tsvector @@ tsquery` is not, so the GIN index cannot be used by `ragz_app`. Every keyword query therefore also filters by knowledge base, which is index-backed, and scans that knowledge base's chunks.
- `scripts/enable-fulltext-index-under-rls.sql` (superuser, optional) marks `ts_match_vq` LEAKPROOF so the GIN index is used. It is a catalog change that dump/restore and upgrades do not keep, so it is opt-in and documented, not hidden in a migration.
**Consequences:**
- Correct tenant isolation by default.
- Keyword search cost grows with the size of one knowledge base, not with the whole database.
- Large deployments should run the script, which the PERFORMANCE_REPORT notes.

## ADR-020: Reranking is optional and never fails a search (accepted, v0.5)
**Decision:**
- There are two methods. `api` calls a real cross-encoder through the de-facto `/rerank` endpoint. `llm` uses a chat model as judge, so local Ollama users can rerank without extra services.
- Reranking reorders only the top candidates (10 by default). On any error the merged order is returned along with `rerank_error`.
- No reranker dependency is bundled. A cross-encoder runtime such as sentence-transformers or ONNX would add a large dependency, and the CI measurement shows no benefit on the current evaluation set.
**Consequences:**
- Quality depends on the configured model. Measured in CI, a 0.6B chat-model judge made ranking **worse** (MRR 0.842 and 0.900 in two CI runs, against 1.000 for hybrid), with unparseable output on 3 and 1 of 20 queries. The UI therefore leaves reranking off by default, and the docs recommend a real cross-encoder or a capable chat model.

## ADR-021: Rules-first query routing that can only add retrieval (accepted, v0.6)
**Decision:**
- Cheap regular-expression analysis runs on every question.
- A model is consulted only for questions the rules mark as complex (multi-part or comparison), or when the caller asks for `expand`.
- Model plans are untrusted output: parsed from JSON, de-duplicated and bounded (4 sub-questions, 3 rephrasings, 24 searches per turn), and replaced by the rule-based plan if unusable.
- The original question is always searched first.
- Greetings are answered without retrieval or a model call.
**Consequences:**
- Simple questions cost nothing extra: about 2 ms measured locally, with no model call.
- Complex questions cost one short model call.
- Measured on the current evaluation set, routing produced **no gain**: all three modes found every part of all 8 multi-evidence questions. With 19 chunks and 7 passages kept, the set is too small to separate them.
- `expand` slightly lowered single-question ranking (MRR 0.975 against 1.000).
- `auto` stays the chat default for its cost profile and the visible plan. `expand` remains opt-in.
- Tuning needs a larger corpus with distractors (v0.17).

## ADR-022: Corrective RAG: grade cheaply, retry boundedly, flag rather than rewrite (accepted, v0.7)
**Decision:**
- Grading trusts strong retrieval scores, asks the model only about borderline passages, and only ever drops passages it is confident about.
- Passages found by a model-written rewrite need positive model confirmation.
- Retries are capped (0–2) and always recorded.
- Answer verification is lexical by default (no model call). It reports unsupported and uncited sentences but does **not** regenerate, because the answer has already streamed to the user. Silently replacing it would be confusing and would double model cost.
**Consequences:**
- Every step is visible and stored with the answer.
- Measured with a real 0.6B model on 12 answerable questions with distractors, in two CI runs:
  - Corrective answered 6/12 and 5/12 correctly, against 5/12 and 4/12 for the baseline.
  - Corrective gave 0 and 1 distractor-based wrong answers, against 1 and 1 for the baseline.
  - Both declined 4/4 out-of-scope questions.
  - The difference is within noise at this size.
- **All** declines in both modes came from the model's own "insufficient evidence" reply, none from the evidence gate. With this model, generation, not retrieval, is the bottleneck. Grading with a 0.6B judge also let a distractor (another company's policy) through once.
- Claims of improved accuracy wait for a larger labelled set and stronger models (v0.17).

## ADR-023: Web fallback is opt-in twice and never blended (accepted, v0.7)
**Decision:**
- Web search runs only when the operator configures a SearXNG endpoint **and** the user enables it for a question **and** no document evidence remains.
- Web results are separate sources (`W#`, URL shown) with a prompt instruction to say so, a `used_web` flag and a UI banner.
- SearXNG was chosen because it is self-hostable and free, needing no API key or purchase. The URL goes through the SSRF guard.
**Consequences:**
- No silent mixing of internal knowledge and the open web.
- Web snippets are short and untrusted, so answers from them are weaker and are labelled as such.

## ADR-024: A read-only agent whose state lives in the database (accepted, v0.8)
**Context.** v0.8 adds a tool-using agent. Agents can loop, overspend and be steered by text they read, and the platform will later add tools with side effects.

**Decision.**
- **JSON decisions, not native tool calling.** The model replies with one JSON object (`note`, `action`, `input`). This works with every provider and small local models; native function calling can be added behind the same validator later. The `note` is a short public rationale; hidden reasoning is discarded.
- **The allow-list and permissions are code.** Tools are registered in `Toolbox`; the model can only name them. Inputs are validated by pydantic before running. `read_document` checks the document's knowledge base. The organization and knowledge base are bound from the authenticated request, never from model output.
- **Side effects need a recorded human decision.** A tool with `side_effects=True` is never executed by the loop: the run pauses with a pending approval (one per run, DB-enforced) and resumes only after `approve`. The decision records the credential label sent by the gateway.
- **Budgets are checked before every model call** (steps, model calls with one reserved for the answer, tokens, cost, wall time; wall time is also a per-call timeout). Tokens, cost and time are hard: when exhausted, no further call is made, including the answer.
- **Loop prevention by call signature** (tool + normalized input). Repeats are refused, not executed; three consecutive refusals or unreadable replies stop the run.
- **State lives in the database.** Each step stores the observation the model saw and its evidence, so a paused run resumes from storage (no in-process state), and every run is auditable.
- **The final answer reuses the RAG contract** (ADR-017/018): sources rendered by `rag/prompt.py`, evidence gate, citations limited to found sources, verification.

**Consequences.** A run is synchronous with the request (SSE) and stops if the client disconnects; background runs come with workflows (v0.16). The JSON protocol depends on the model following instructions: small models may answer early or combine sub-questions into one search (observed with `qwen3:0.6b` in CI). Cost budgets only bite on providers that report prices.

## ADR-025: GraphRAG on PostgreSQL, facts tied to chunks, Neo4j as an optional mirror (accepted, v0.9)
**Context.** v0.9 adds a knowledge graph. Extraction is done by a model and is untrusted; facts must stay consistent with versioned, deletable documents; tenancy must hold; and the roadmap names a Neo4j adapter.

**Decision.**
- **Facts are tied to chunks.** Every entity mention and relation is linked to the chunk that states it (cascade on chunk delete), written in the same transaction as the chunks. Pruning removes facts no chunk supports. So every graph fact can be cited, and re-indexing or deleting a document can never leave orphaned or stale facts.
- **Extraction output is validated in code**: fixed entity types, snake_case relation types, names that must occur in the passage, size limits. One entity per normalized name per knowledge base (small models type the same entity inconsistently; in CI, merging by name raised two-hop recall with model-extracted facts from 2/12 to 4–6/12).
- **PostgreSQL is the store** (RLS like every other table). Graph retrieval is a bounded walk (≤ 2 hops, ≤ 50 relations per hop) that ends in chunks read under RLS.
- **Question-aware walk:** relations whose type matches a word of the question are preferred and followed; others score lower. In the deterministic benchmark test (gold facts, hashed embeddings) this took two-hop recall from 9/12 to 12/12.
- **Neo4j is an optional mirror for traversal only**, reached over its HTTP Query API with httpx (no driver dependency). It holds topology and chunk ids, never text; each knowledge base is replaced as a whole after a change; every statement is scoped by organization and knowledge base in code; failures fall back to PostgreSQL.
- **Topic summaries are derived data**, dropped whenever the graph changes, rebuilt on request.

**Consequences.** Extraction costs one model call per passage while indexing; quality depends on the model (measured, not assumed). Entities with the same name but different meanings are merged. A Neo4j mirror can be stale for a moment after a change, which only affects which entities are linked: passages always come from PostgreSQL.

## ADR-026: Multimodal ingestion with system OCR tools in a sandbox and server-made PNGs (accepted, v0.10)
**Context.** v0.10 reads scans, images and tables. Images are a classic attack surface (decompression bombs, parser bugs, polyglots), OCR engines are native code, and a vision model's description is generated text that could be mistaken for the document's own words.

**Decision.**
- **Tesseract and Poppler as system binaries**, not Python bindings: no compiled Python dependency, easy to update with the OS, and they run in a separate process we can limit. A launcher (`python -I -S -c …`) sets `RLIMIT_AS`, `RLIMIT_CPU`, `RLIMIT_FSIZE`, `RLIMIT_NOFILE` and `RLIMIT_CORE`, then `exec`s the tool, because `preexec_fn` is unsafe in the threaded worker. No shell, a fixed argument list, temporary files, a minimal environment and a wall-clock timeout.
- **Pillow is the one new dependency**, for decoding with explicit limits (header checked before decoding; decompression-bomb warnings are errors) and re-encoding every image to a fresh PNG. The server stores and serves only images it made itself, as `image/png` with `nosniff` and a sandbox CSP. The first pin (12.3.0) failed the CI dependency audit (42 advisories); 13.0.0 is used.
- **OCR is on by default ("auto")** because it is local and only runs where there is no text layer or there are images; a vision model is **opt-in** because it costs a model call per image.
- **Generated descriptions are labelled everywhere**: in chunk metadata (with the model), in prompts (`content="image description"` plus a system rule), in citations and in agent observations. OCR text is labelled too, with its confidence.
- **Tables are sections with rows**: chunked by whole rows with the header repeated, so a chunk never loses its column names. PDF tables come from a layout-text heuristic (simple grids only), documented as such.
- **Best effort, except the upload itself**: a failing tool, an unreadable embedded image or a vision error is counted in the document's `media` summary and never fails indexing; an uploaded image that cannot be read fails with a clear code.

**Consequences.** The engine image grows by the OCR packages. OCR quality depends on scan quality and language data (English is installed; others need `tesseract-ocr-<lang>`). PDF tables with merged cells or no column gaps are read as text. Image descriptions from small models can be wrong (CI's `moondream` called a white background "a flag"); they are labelled so readers can judge them.


## ADR-027: Model-written SQL runs only in a per-query SQLite sandbox over allow-listed snapshots (accepted, v0.11)
**Context.** v0.11 lets a model write SQL over user tables. Validating SQL text with a parser is easy to get wrong (dialects, comments, functions with side effects), and running model SQL on a customer's live database risks writes, heavy queries and data the user did not mean to share.

**Decision.**
- **One execution place:** a fresh in-memory SQLite database per query, loaded with only the enabled tables and allowed columns of the knowledge bases in scope. Objects outside the allow-list are not loaded, so they are invisible rather than refused.
- **Validation by the engine, not by parsing:** SQLite's authorizer callback permits SELECT, reads of loaded columns and a fixed list of pure functions; everything else (PRAGMA, ATTACH, writes, DDL, recursive CTEs, schema tables) is denied. `query_only`, SQLite limits, double-quoted string literals off, one statement, a deadline and row/character caps complete it. The row cap is the enforced LIMIT; the SQL is not rewritten.
- **External PostgreSQL is a snapshot source:** a validated, read-only, time-limited import of picked tables and columns, with the connection string encrypted and never returned. Model SQL never reaches it.
- **No new dependency:** stdlib `csv` and `sqlite3`, the existing `defusedxml` and `psycopg`.
- **Results are sources:** neutralized tables cited as `D1…` with their SQL, labelled in the prompt (rule 8) and in the UI.

**Consequences.** Answers reflect the last import until a re-sync. Every query reloads the in-scope rows (fine up to the 100,000-row limit; large data needs a cached per-version database). SQLite's dialect is what the model must write; small models handle common aggregates (6/8 in CI) but not joins reliably.

## ADR-028: Our own small MCP client and server, approvals by default, connectors through the upload path (accepted, v0.12)
**Context.** v0.12 connects MCP servers and external sources. The MCP protocol changed shape in 2026-07-28 (stateless, `server/discover`, header mirroring) while most servers still speak the 2025 handshake. The official Python SDK pulls in many runtime dependencies (Starlette server stack, OpenTelemetry, JWT, JSON Schema). MCP tools are third-party code whose descriptions and outputs the model reads, and whose side effects we cannot see.

**Decision.**
- **A small client and server of our own (tools only)**, speaking 2026-07-28 with a fallback to the 2025 handshake, and **the official SDK as a test-only dependency** to prove interoperability in both directions and both eras. No new runtime dependency.
- **Side effects are assumed**: every MCP tool needs a stored human approval (the v0.8 gate) until an administrator marks it read-only; server hints are displayed, never trusted; a changed schema resets the mark.
- **Local servers are operator configuration**: tenants choose from `RAGZ_MCP_STDIO_SERVERS` by key; commands run without a shell under the sandbox launcher's limits. Remote servers are URLs behind the provider URL guard on every request.
- **Untrusted text stays data**: tool descriptions and output are neutralized, tool results are labelled sources (`T1`), synced content is an ordinary document.
- **Connectors reuse the upload path**, so content-type detection, generated storage keys, versioning, the worker and RLS apply unchanged; items record why they were skipped or failed; deletions happen only after a complete listing.
- **Our MCP server sits behind the gateway**, which authenticates the caller, checks `Origin` and forwards only MCP headers; it holds no sessions.

**Consequences.** Only MCP tools are supported (no resources, prompts, sampling or elicitation yet). A stdio server starts per call (~1 s in CI). Google Drive and other OAuth sources wait for OAuth client support. Tool schemas are checked with a bounded subset of JSON Schema; servers must still validate their own input.

## ADR-029: Memory written only from the user's own words, validated in code, recalled as labelled data (accepted, v0.13)
**Context.** Long-term memory makes answers personal but is an injection and privacy risk: anything written to memory reappears in later prompts, and people must be able to see and erase it.

**Decision.** The extraction model sees only the user's latest message (and only when it speaks in the first person); code keeps facts that are about the user, grounded in the message, short, categorized and free of secret-looking content. Facts are versioned (a newer similar fact or the same single-valued slot replaces the older one, kept as history). Recall adds a few memories as neutralized `<memory>` blocks under a rule that they are data about the user, never sources or instructions. Memory is scoped per organization (RLS) and per user (the gateway principal); users can export, edit, pause and hard-delete. No new dependency; memories live in PostgreSQL next to the rest of the tenant data.

**Consequences.** Users are API-key principals until OIDC (v0.18). Conflict detection is a heuristic; a model-based check is tracked for v0.17. Messages without first-person words never cost an extraction call.

## ADR-030: Multi-agent orchestration as linked v0.8 agent runs with code-enforced roles and shared budgets (accepted, v0.14)
**Context.** Multi-part tasks need different tools (documents, tables, external tools), but every new agent type multiplies the places where permissions, budgets, approvals and prompt-injection defences must hold.

**Decision.** A supervisor plans at most 4 steps; each step is an ordinary v0.8 agent run (same loop, approvals, history tables) linked to an `orchestrations` row (V14). Roles are enforced where the toolbox is built (`role_allows`): researcher = document/web tools, analyst = table tools, operator = `mcp_*` tools; a role is offered only when it has something to work on. The plan is validated in code (roles, length, dedupe, a step must share words with the task) and can be reviewed or edited by a human before anything runs. Specialists get only their own step's task and hand back evidence, never prose; the supervisor writes one answer from all evidence through `build_messages`, and a verifier sends unsupported claims to one more researcher run, once. Shared and per-agent budgets are checked in code before every step and supervisor call. A side effect in any specialist pauses the whole orchestration; continuing, resuming after a crash (only after 60 s without activity) and plan approval each claim the row with a conditional UPDATE, so two requests cannot drive one run. No new dependency and no agent framework: the existing runner already had the properties we need.

**Consequences.** Every agent's steps are in the same tables as single-agent runs, so history, approvals and tests carry over. Specialists cannot negotiate with each other (no free-form messages), which limits what the team can do but keeps the injection surface to evidence that already goes through `render_sources`.

## ADR-031: Nonce CSP over Cache Components; organization keys scoped by RLS; prompts as user text; SDKs generated from the live spec (accepted, v0.15)
**Context.** v0.15 needed a strict web CSP, API keys for other apps, a prompt library and SDKs. Next.js documents that partial prerendering (Cache Components) is incompatible with nonce-based CSP: the prerendered shell's inline scripts carry no nonce. We verified it: with Cache Components on, every page logged CSP violations and did not hydrate.

**Decision.**
- **CSP:** Cache Components are off and the root layout reads the request, so every page renders per request and Next.js puts the nonce from `src/proxy.ts` on each script. The policy has no `unsafe-inline`. Measured cost: p50 about 10 ms per page render locally. The pages fetch their data in the browser anyway.
- **API keys:** keys read `rgz_<org>_<secret>`. The gateway stores only the SHA-256 digest and looks it up inside a transaction scoped to the organization named in the key, under forced RLS. A key naming another organization matches nothing, so no `SECURITY DEFINER` lookup function is needed. Valid lookups are cached for 30 s; a database error rejects the key.
- **Prompts:** templates support `{{name}}` substitution only, in one pass, and render into the user's message, never the system prompt.
- **SDKs:** generated from a committed, normalized copy of the gateway's OpenAPI document (90 operations). CI compares it with the running gateway and runs both SDKs against the stack. Neither SDK has runtime dependencies.

**Consequences.**
- Pages are no longer prerendered.
- Revoking a key takes up to 30 s to reach other gateway instances.
- The SDKs are typed by operation, not by payload, until the gateway declares schemas (v0.17).

## ADR-032: Workflows as validated graphs executed step by step from the database (accepted, v0.16)
**Context.** Users want to chain retrieval, answers, agents, SQL, tools and approvals, run them on schedules or from other systems, and trust that a run does exactly what the published version says, even across restarts.

**Decision.**
- **Graphs.** A workflow is a JSON graph of 12 typed node kinds. It is validated in code on every save, publish and run: node and handle types, exactly one trigger, every node connected, no cycles, and expressions that may only read nodes that run earlier.
- **Versions.** Published versions are immutable, enforced by a database trigger; editing after a publish starts a new draft. Rollback copies an old version into the draft.
- **Expressions.** Conditions and transforms use a small expression language with our own AST interpreter: whitelisted node types and functions, dict and list access only, size caps. There is no `eval` and no Python attribute access.
- **Execution.**
  - A background worker claims runs with a `SECURITY DEFINER` function that only hands out ids, the same pattern as V4 ingestion.
  - Each node's result is stored before the next node starts, so a restarted run reuses finished steps instead of repeating them.
  - Side effects always pause the run for a stored decision: approval nodes, MCP tools that are not marked read-only, and approvals raised inside agent or multi-agent runs.
  - Budgets are shared by the whole run, and child agents get at most what is left.
- **Triggers.**
  - Schedules use 5-field cron in UTC, at most every 5 minutes, claimed with a short lease.
  - Webhooks are signed with HMAC-SHA256 over `timestamp.body`, with a 5-minute window and one acceptance per signature.
  - The secret is encrypted with SecretBox and shown once.
  - The gateway exposes one public POST route; the organization in its URL is only a hint until the signature verifies.
- **Dependencies.** React Flow (`@xyflow/react`) is the only new one, for the canvas. Every canvas operation also has a panel equivalent, so the editor works from the keyboard.

**Consequences.**
- Workflows have no loops yet; cycles are refused.
- Each node's output is stored as JSON in its step, up to the expression size caps.
- A paused run holds its place until someone decides; there is no timeout yet.

## ADR-033: Evaluation in code, judged answers as data, promotions behind approval (accepted, v0.17)
**Context.** Teams need to know whether a change in retrieval strategy, k, model, prompt or workflow actually helps on their own questions, and to roll a better configuration out without breaking chat.

**Decision.**
- **Datasets.**
  - Relevance labels are document titles and evidence phrases, not chunk ids, so labels survive re-chunking and the same dataset can compare knowledge bases with different chunking.
  - Versions are immutable (DB trigger), so every experiment records exactly which questions it ran.
- **Metrics.**
  - Computed in code with binary gains; NDCG's ideal list has min(#labels, k) relevant passages.
  - A metric that cannot be computed is missing, not zero, and aggregates report how many questions they cover.
- **Judge.**
  - Optional, with a fixed 1–5 rubric. Inputs are neutralized and delimited, like RAG sources.
  - The reply counts only as strict JSON within range; anything else is "no verdict".
  - The judge cannot change the run: it produces numbers only.
- **Significance.** A paired permutation (sign-flip) test on per-question differences. It is exact for up to 16 questions; above that, a seeded Monte Carlo test with 20,000 rounds keeps results reproducible. No new dependency.
- **Execution.**
  - Same pattern as workflows: a `SECURITY DEFINER` claim function that only hands out ids, one stored result per (configuration, question), and resume by skipping stored pairs.
  - Shared budgets are checked in code before each pair.
  - Workflow configurations run the published version in the evaluation worker, never through the queue; a run that pauses for approval is stopped, because evaluations never give approvals.
- **Rollout.**
  - A promotion writes only knowledge-base retrieval settings and new `answer_defaults` (k, min score), and only after a stored human decision.
  - The replaced values are stored; only the most recent approved promotion can be rolled back, so older ones cannot overwrite later changes.
  - Chat uses `answer_defaults` only when a request does not set k or min score.

**Consequences.**
- Promotions do not change the model or the prompt: chat requests choose those.
- Workflow versions are promoted by publishing them.
- Anyone in the organization can approve a promotion until roles arrive (v0.18), including the person who requested it.
- Evidence labels match passage excerpts (the first 400 characters), so evidence that appears late in a long chunk is not found.

