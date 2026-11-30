# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/). Versioning: SemVer (0.x = pre-release).

## [0.17.0] - 2026-11-30: Evaluation & optimization studio
### Added
- **Datasets** (V17).
  - Questions with an expected answer, expected sources (document titles), evidence phrases and whether the system should decline.
  - Sources: JSON, an import (CSV with `|`-separated lists, or JSON), or existing conversations, where each answered question becomes a case with its cited titles.
  - Versioned; versions are immutable (DB trigger); at most 500 questions per version.
- **Metrics computed in code** (`evaluation/metrics.py`).
  - Retrieval: Recall@K, Precision@K, MRR, NDCG@K, hit rate.
  - Answers: word-overlap F1 with the expected answer, citation correctness, refusal correctness, latency, tokens, cost.
  - A metric that cannot be computed for a question is missing, never zero.
- **LLM judge** (optional, per experiment): faithfulness and answer relevance on a fixed 1–5 rubric, scaled to 0–1.
  - Question, passages and answer reach the judge only as neutralized, delimited data.
  - A reply that is not valid JSON on the rubric is "no verdict", never a guess.
- **Experiments**: a dataset version against 1–4 configurations.
  - A configuration is RAG (knowledge base, strategy, k, min score, model, stored prompt version, corrective RAG) or a published workflow version.
  - Comparing knowledge bases with different chunking compares chunking.
  - Runs in the background; every (configuration, question) result is stored before the next, so an experiment resumes after a restart without repeating work and can be stopped.
  - Shared budgets: pairs, model calls, tokens, cost, time.
  - Evaluation answers are not kept as conversations.
- **Comparisons**: every configuration against the baseline with a paired, two-sided permutation (sign-flip) test, exact up to 16 questions and seeded Monte Carlo above.
- **Suggestions**: the best configuration on the primary metric, flagged when the difference is not significant.
- **Promotions**:
  - A suggested RAG configuration can be requested as the knowledge base's defaults (retrieval strategy; k and minimum score as new `answer_defaults`, used by chat when a request does not set them).
  - Nothing changes until someone approves; the decider is recorded and there is one pending promotion per knowledge base.
  - The previous settings are stored, and the most recent approved promotion can be rolled back.
- **Regression gates**:
  - A dataset, one configuration and metric thresholds (minimums; maximums for latency, tokens and cost).
  - Run on demand (API/SDK, e.g. from CI) or on a cron schedule (UTC, at most every 5 minutes); the verdict lists every failing metric.
- **API**:
  - `/api/v1/eval-metrics`, `/api/v1/eval-datasets` (+ `/{id}`, `/versions`, `/versions/{n}`).
  - `/api/v1/eval-experiments` (+ `/{id}`, `/stop`, `/promotions`).
  - `/api/v1/eval-promotions` (+ `/{id}/decision`, `/rollback`).
  - `/api/v1/eval-gates` (+ `/{id}`, `/runs`).
  - The SDKs are regenerated.
- **Web**:
  - Evaluation Studio: datasets with import, new experiments with up to 4 configurations and a judge, the experiment list, gates with thresholds, promotions with approve, deny and roll back.
  - Experiment page: metrics per configuration with the best marked, comparisons with p-values, suggestion and promotion request, and a per-question drill-down with answers, retrieved passages marked relevant or not, and the judge's reason.
  - Dataset page: versions and questions.

## [0.16.0] - 2026-11-30: Visual workflow builder
### Added
- **Workflow Builder.**
  - A React Flow canvas (new dependency `@xyflow/react` 13.0.3) plus a keyboard-accessible panel: add, select, configure, connect and disconnect nodes, delete with the Delete key or a button.
  - 12 typed nodes:
    - trigger;
    - prompt template (inline or from the Prompt Library);
    - retrieve, answer (RAG), agent, multi-agent team, SQL question;
    - MCP tool;
    - condition (true/false), approval (approved/denied);
    - transform, output.
- **Validated in code** on every save, publish and run (`workflows/graph.py`):
  - node types and settings;
  - output handles per node;
  - exactly one trigger, at least one output, every node connected, no cycles;
  - both branches of a condition connected;
  - expressions that may only read nodes that run earlier.
  Problems are shown per node, and invalid drafts can be saved but never published or test-run.
- **Safe expressions** (`workflows/expr.py`): Python-like syntax evaluated by our own interpreter.
  - Allowed: whitelisted functions, dict and list access, size limits.
  - Not allowed: `eval`, Python attribute access, comprehensions, lambdas or `**`.
  - Text fields use `{{ … }}` placeholders, rendered in one pass.
- **Versions** (V16): one draft per workflow, immutable published versions (enforced by a DB trigger), a diff between any two versions (nodes and connections), and rollback into the draft.
- **Runs in the background.**
  - A worker claims queued runs, or runs whose worker stopped, through a minimal `SECURITY DEFINER` function.
  - Every node's step (output, usage, timing, and the child agent or team run) is stored before the next node starts, so a run resumes after a restart without repeating finished steps.
  - Runs can be stopped.
  - Budgets are shared by the whole run (steps, model calls, tokens, cost, time), and child agents get at most what is left.
- **Approvals:** approval nodes, MCP tools that are not marked read-only, and approvals raised inside agent or multi-agent runs pause the run. A stored decision queues it again; the decider is recorded.
- **Triggers.**
  - Manual or API, with test runs of the draft.
  - Schedules: 5-field cron in UTC, at most every 5 minutes.
  - Signed webhooks: `POST /api/v1/hooks/{organization}/{trigger}` with `X-Ragz-Timestamp` and `X-Ragz-Signature: sha256=HMAC(secret, timestamp.body)`, a 5-minute window, and one acceptance per signature. The secret is encrypted and shown once.
- **Templates:** Document Q&A, Research report with agents, Data question with SQL, Triage with approval.
- **API:** `/api/v1/workflows` (+ `/{id}`, `/validate`, `/draft`, `/publish`, `/versions/{n}`, `/diff`, `/rollback`, `/runs`, `/triggers`), `/api/v1/workflow-runs` (+ `/{id}`, `/stop`, `/approvals/{id}`), `/api/v1/workflow-triggers/{id}`, `/api/v1/workflow-templates`, `/api/v1/hooks/{org}/{trigger}` (public, signature-checked). The SDKs are regenerated.
- **Web:** Workflow Builder (list, recent runs), editor (canvas, panel, problems, save, publish, test runs with a live step view and approvals, versions with diff and restore, triggers), Workflow Templates.

## [0.15.0] - 2026-11-30: Complete frontend workspace
### Added
- **Every module navigable:** six new pages.
  - RAG Strategy Studio: one query through several retrieval strategies side by side, with timings and how many results they share.
  - Prompt Library.
  - Embeddings: models from every provider, and which knowledge bases use them with their dimensions.
  - Developer Portal.
  - API Keys.
  - Settings: theme, default chat model, memory status, access links and system status.
- **Command palette** (Ctrl/Cmd+K, or the header search button):
  - Searches pages, actions, knowledge bases, documents, conversations, and agent and multi-agent runs.
  - Arrow keys, Enter and Esc; it opens as a native modal dialog, so focus stays inside.
  - Deep links: `/chat?conversation=`, `/agents?run=`.
- **Mobile navigation:** a menu drawer with the full navigation on small screens.
- **Content-Security-Policy with a fresh nonce per request** (`src/proxy.ts`): `script-src 'self' 'nonce-…' 'strict-dynamic'`, no `unsafe-inline`, `frame-ancestors 'none'`.
- **Organization API keys** (V15 `api_keys`, forced RLS):
  - A key reads `rgz_<org>_<secret>`. Only its SHA-256 digest is stored; the key is shown once and listed by its last 4 characters.
  - Keys can expire, are revoked immediately, and record when they were last used.
  - The gateway authenticates a key inside its own organization's RLS context, so audit records name `key-<id>`.
  - API: `/api/v1/api-keys`.
- **Prompt Library** (V15 `prompts`, `prompt_versions`, forced RLS, same-org trigger):
  - Versioned templates with `{{variables}}`, rendered by plain substitution only, in one pass.
  - The rendered text is the **user's** message in chat (`"prompt": {"id", "version", "variables"}`) and in agent runs.
  - Preview, render on the server, "Ask in chat".
  - API: `/api/v1/prompts` (+ `/{id}`, `/{id}/versions`, `/{id}/render`).
- **Conversations:** rename (`PATCH /api/v1/conversations/{id}`) and export as Markdown with each answer's sources, or as JSON (`/export`).
- **Providers:** edit in place (`PATCH /api/v1/providers/{id}`): base URL (checked by the URL guard), enabled, prices, replace or clear the API key. The name and kind stay fixed.
- **SDKs** (`sdks/`):
  - Generated by `sdks/generate.mjs` from a normalized snapshot of the gateway's OpenAPI document (90 operations in 13 areas).
  - TypeScript (`@ragzentro/sdk`, no dependencies) and Python (`ragzentro`, standard library only).
  - Both have auth, RFC 9457 errors and Server-Sent Events helpers.
  - CI checks the snapshot against the running gateway and runs both SDKs against the full stack.

### Changed
- **Next.js Cache Components are off** and every page renders per request: a prerendered shell cannot carry a CSP nonce (ADR-031).
- Version 0.15.0.

## [0.14.0] - 2026-11-30: Multi-agent orchestration
### Added
- **Supervisor and specialists** (`ai_engine/agents/orchestrator.py`). The supervisor plans a task into at most 4 steps for a **researcher** (documents, and the web when enabled), a **data analyst** (tables) or a **tool operator** (MCP tools). A role is offered only when it has something to work on (no tables → no analyst, no MCP tools → no operator). Each step runs as an ordinary v0.8 agent run linked to its orchestration; its tools are filtered by role where the toolbox is built (`role_allows`), not by the prompt.
- **Plan validated in code:** unknown roles, duplicates, steps beyond 4 and malformed JSON are dropped (fallback: one researcher step on the whole task); a step that shares no word with the task (e.g. a copied role description) gets the whole task instead.
- **Isolation:** a specialist sees only its own step's task, never the other agents' work, and hands back evidence only (no prose answer). The supervisor writes one answer from all evidence through `build_messages`, so documents, query results, tool output and other agents' findings all reach the model as neutralized source blocks.
- **Verifier:** the combined answer is checked claim by claim (lexical, or model when chosen and within budget); unsupported claims go back to one more researcher run (role `verifier`, search/read only) and the answer is rewritten from the larger evidence, **once**. What is still unsupported stays visible in the verification.
- **Shared budgets** across every agent of a run (steps, model calls, tokens, cost, time; caps 48 / 80 / 600k / $10 / 30 min) plus per-agent limits; each specialist gets the smaller of its limits and what is left, checked in code before every step and every supervisor model call.
- **Human control:** `review_plan` stops after planning so a person can approve, edit (role + task per step) or discard the plan; a side-effect tool in any specialist pauses the whole run until approved or denied; stop at any time (takes effect before the next step); runs interrupted by a crash or restart resume from the database (finished steps kept, the interrupted step re-run), but only after 60 s without activity. Plan approval, decisions and resume claim the row with a conditional update, so two requests cannot drive the same run.
- **Execution tree:** `GET /orchestrations/{id}` returns the plan, shared usage (with the supervisor's own share) and every agent with its steps and pending approval; each citation names the agent and step that found it.
- **Schema V14:** `orchestrations` (forced RLS, same-organization trigger), `agent_runs.orchestration_id` / `step_index` / `role` (cascade delete, same org and knowledge base enforced). `checks.sql` 28.
- **API:** `/api/v1/knowledge-bases/{id}/orchestrations` (SSE: orchestration, plan, agent, step, approval, agent_done, verifier, answer, done), `/api/v1/orchestrations` (+ `/{id}`, `/{id}/plan`, `/{id}/approvals/{approvalId}`, `/{id}/resume`, `/{id}/stop`, DELETE). The actor recorded on decisions is the gateway principal.
- **Web:** Multi-Agent Workspace (task, shared and per-agent budgets, plan review and editing, live agent tree with every step, approvals naming the agent, answer with "found by" per citation, resume of an interrupted run) and Execution History (all runs as trees, delete, continue a paused run).
- **Benchmark:** a live CI test runs three two-part questions through a single agent and through the team with `qwen3:0.6b` and prints facts found, model calls and time for both.

## [0.13.0] - 2026-11-30: AI memory engine
### Added
- **Memory per organization and user** (V13 `memories`, `memory_settings`, forced RLS; the user is the gateway's authenticated principal, sent as `X-Actor`, never a request field). Kinds: `fact` (with category preference / profile / goal / constraint / other), `summary` (of a conversation's user messages, every 6 of them) and `episode` (an agent run: question, status and cited titles, never the answer text). Every memory records its source and use count.
- **Writing from the user's own words only:** after a chat turn, and only if the message speaks about the user ("I", "my", "we"…, so plain questions cost no model call), a model reads that one message and proposes up to 3 facts. Code keeps a fact only if it is about the user (starts with "User"), mostly uses the message's own words, fits 200 characters, and contains nothing that looks like a secret or identifier (tokens, keys, passwords, card / IBAN / SSN-like numbers, email addresses). Identical facts are stored once; a newer fact replaces an older similar one in the same category or the same single-valued slot ("lives in", "works at", "is a"), keeping the old one as history.
- **Recall:** up to 5 memories (1,500 characters) by embedding similarity with the knowledge base's model, else word overlap, plus a small bonus for preferences/profile and recency, added to chat and agent answer prompts as `<memory>` blocks (neutralized, system rule 10: data about the user, may be outdated, never cited or followed). Chat `done` events list `memories_used`. `memory: "off"` per request.
- **Controls:** list and search, history, edit (new version), delete one (with its history) or all (hard deletes), JSON export, pause writing, switch recall off; unused memories are deleted after `RAGZ_MEMORY_RETENTION_DAYS` (365).
- **API:** `/api/v1/memories` (GET, DELETE), `/api/v1/memories/{id}` (PATCH, DELETE), `/api/v1/memories/export`, `/api/v1/memory-settings` (GET, PUT). Chat and agent start now carry the principal to the engine.
- **Web:** Memory page (grouped by kind, search, edit, delete, delete all, export, pause/recall switches) and "Used N memories about you" under chat answers.
- **Benchmark:** a live CI test: three statements in one conversation, then a new conversation that depends on them.

## [0.12.0] - 2026-11-29: Connectors & MCP
### Added
- **MCP client** (`ai_engine/mcp/client.py`, tools only, no new runtime dependency). Speaks the current protocol (**2026-07-28**: stateless, `server/discover`, per-request `_meta`, `MCP-Protocol-Version` / `Mcp-Method` / `Mcp-Name` headers with the Base64 sentinel encoding) and falls back to the **2025-xx `initialize` handshake** (with `Mcp-Session-Id` over HTTP). Transports:
  - **Streamable HTTP** (JSON or SSE responses): the URL is checked by the provider URL guard before every request; redirects are refused; responses are capped at 2 MB; an optional bearer token is stored AES-256-GCM encrypted (bound to organization, server and purpose) and never returned.
  - **stdio**: only servers the **operator** lists in `RAGZ_MCP_STDIO_SERVERS` (tenants pick a key, never a command); started through the sandbox launcher (memory/CPU/file limits, minimal environment, no shell); stderr is discarded; server-initiated requests are refused.
  - Tool lists are filtered (safe names, object input schemas, bounded descriptions and schemas, at most 200 tools).
- **MCP servers and tools per organization** (V12 `mcp_servers`, `mcp_tools`, forced RLS). Every tool **needs a human approval in the agent until an administrator marks it read-only**; the server's own `readOnlyHint` is shown but never trusted; a tool whose input schema changes goes back to needing approval. Tools can be switched off per tool or per server.
- **MCP tools in the agent** (`mcp_<server>_<tool>`, up to 40 per run, `mcp` option): arguments are checked against the tool's JSON Schema (a bounded subset; `pattern` is left to the server) before anything is sent; descriptions and output are neutralized; results are evidence cited as **T1…** (`kind="tool result"`, system rule 9). Built-in tools win name clashes.
- **RAGZentro as an MCP server** (`POST /api/v1/mcp`, Streamable HTTP, both protocol eras, no sessions; `GET`/`DELETE` → 405): `list_knowledge_bases`, `search_knowledge_base`, `ask_knowledge_base` (cited answers; the conversation is stored like a chat). Authenticated by the gateway's API key; the gateway refuses foreign `Origin` headers (DNS-rebinding protection) and passes only the MCP protocol headers on. Header/body mismatches return `-32020`, unsupported versions `-32022` with the supported list.
- **Connectors** (V12 `connectors`, `connector_items`, `connector_syncs`, forced RLS; one running sync per connector): synced pages and files become **versioned documents** through the normal upload path (type detected by content, generated storage keys), unchanged items are skipped, removed items are deleted only after a complete listing, and citations link to the original (`source_uri`).
  - **Web pages:** breadth-first crawl of allowed domains (default: the start hosts), optional path prefix, page/depth limits, robots.txt and `nofollow`, a polite delay, the URL guard on every request and redirect hop (at most 3), HTML/PDF/Markdown/text only.
  - **GitHub:** one branch of a repository through the REST API (base URL from operator configuration), optional read-only token stored encrypted, unchanged files recognised by blob SHA and not downloaded.
  - **Shared folders:** only roots the operator lists (`RAGZ_CONNECTOR_FOLDER_ROOTS`); paths resolved inside the root, symbolic links never followed, hidden files skipped.
- **API:** `/api/v1/mcp-servers` (+ `/{id}`, `/{id}/refresh`), `/api/v1/mcp-tools/{id}`, `/api/v1/mcp`, `/api/v1/connector-options`, `/api/v1/knowledge-bases/{id}/connectors`, `/api/v1/connectors/{id}` (+ `/items`, `/sync`).
- **Web:** MCP Tools page (connect remote or operator-configured local servers, per-tool on/off and read-only with a confirmation, the agent-side tool name and parameters); Connectors page (web/GitHub/folder forms, sync now, last sync counts, items with reasons); MCP approvals and tool citations in Agent Runs; "Original source" links in chat citations.
- **Tests:** interoperability with the official MCP Python SDK (`mcp==2.3.0`, **dev dependency only**) in both directions and both eras; a live agent run in CI that uses an MCP tool with `qwen3:0.6b`.
### Changed
- The agent prompt names connected tools ("external tools start with mcp_") and allows answering from tool results.
- Citation markers accept `T1` (tool results) in the engine and the web; retrieval hits carry the document's `source_uri`.

## [0.11.0] - 2026-11-29: SQL & structured data agents
### Added
- **Structured data sources** per knowledge base (V11: `data_sources`, `data_tables`, `data_rows`, forced RLS, same-organization triggers).
  - **Uploads:** CSV/TSV (UTF-8, BOM handled, delimiter sniffed) and XLSX (every sheet becomes a table). Parsed with the standard library and `defusedxml`: ZIP entry and expanded-size limits, DTDs/entities refused, encrypted workbooks refused, formulas never evaluated (only their saved values are read). At most 20 MB, 100,000 rows, 100 columns and 10,000 characters per cell.
  - **Types and names:** column types (integer / real / text) are inferred; table and column names become safe SQL identifiers (lower-case `[a-z][a-z0-9_]*`, reserved words and `sqlite_*` prefixed, unique per knowledge base). The original names are kept for display.
  - **PostgreSQL (read-only snapshot):** discover what a role can read, pick tables and columns, import up to 50,000 rows per table, re-sync later (allow-lists are kept). The connection string must name one network host (no sockets, service or password files, `options` or `hostaddr`); the host is resolved and checked with the provider URL guard (metadata and link-local addresses always refused, private addresses only when allowed); the platform's own database is refused; the session connects to the checked address with `default_transaction_read_only=on`, a 15 s statement timeout and `SET TRANSACTION READ ONLY`, using `psycopg.sql.Identifier` for names. The connection string is stored AES-256-GCM encrypted (bound to organization, source and purpose) and never returned: responses carry `user@host:port/db` only. Driver errors are never echoed.
- **Allow-lists:** a table can be made non-queryable and any column hidden. Hidden tables and columns are **not loaded** into the query sandbox, so a query cannot name them (they do not exist), instead of being refused after the fact.
- **The query sandbox** (`data/engine.py`), the only place model-written SQL runs: for each query a fresh in-memory SQLite database is loaded with the allow-listed data of the knowledge bases in scope. An authorizer allows only `SELECT`, reads of the loaded columns and a fixed list of pure functions (no `PRAGMA`, `ATTACH`, writes, DDL, recursive CTEs, `sqlite_master`, `load_extension`, `randomblob`…); `query_only`; SQLite limits (string length, SQL length, expression depth, compound selects, no attached databases); double-quoted unknown names are errors, not string literals; one statement; a 3 s deadline; at most 200 rows and 200,000 characters returned. The platform's PostgreSQL tables are unreachable from it.
- **Chat data step** (`data`: `auto` by default, `off`): when the knowledge bases have queryable tables, the model writes one SQLite query from the table schema (names, types and a few neutralized sample values); the result becomes source **D1**, listed first, rendered as a table with its SQL in the prompt (`kind="query result"`, system rule 8) and in citations. A refused or failed query is recorded in the trace and the answer falls back to the documents.
- **Agent tools** `list_tables` and `query_data` (read-only, so no approval needed): refusals come back as observations; results are evidence cited as `D1…` with their SQL.
- **API:** `GET /api/v1/knowledge-bases/{id}/data-sources`, `POST …/data-sources/upload`, `POST …/data-sources/postgres/discover`, `POST …/data-sources/postgres`, `POST /api/v1/data-sources/{id}/sync`, `DELETE /api/v1/data-sources/{id}`, `PATCH /api/v1/data-tables/{id}`, `GET /api/v1/data-tables/{id}/rows`, `POST /api/v1/knowledge-bases/{id}/data-query` (`sql`, or `question` + `model`).
- **Web:** Database Explorer page (upload, connect PostgreSQL with a masked connection string and a table/column picker, per-column visibility chips, table on/off, row preview, SQL query with results); query results with their SQL in chat citations and agent runs.
- **Benchmark:** `benchmarks/data`: 8 text-to-SQL questions over two generated tables (60 orders, 8 products), expected answers computed from the rows, run in CI with `qwen3:0.6b`, compared with plain RAG over the same rows as Markdown, plus a planted-instruction check.
### Changed
- `SecretBox` takes a purpose in its associated data (provider keys keep the old value, so existing ciphertexts still decrypt).
- Citation markers accept `D1` (query results) in the engine and the web.

## [0.10.0] - 2026-11-29: Multimodal RAG
### Added
- **OCR for scanned pages and images** (knowledge-base setting `ocr`, default `auto`). PDF pages without a text layer are rendered with Poppler (`pdftoppm`, 200 dpi) and read with Tesseract; uploaded and embedded images are OCR'd too. Words below 40% confidence are dropped; each chunk records its OCR confidence. Both tools run in a sandbox: fixed argument list, no shell, temporary files, minimal environment, and limits on CPU time, memory, file size and open files set by a small launcher before `exec` (no `preexec_fn`), plus a wall-clock timeout. At most 50 OCR pages and 50 images per document.
- **Image uploads** (PNG, JPEG) and **images inside PDF and DOCX files**. Every image is decoded by Pillow under limits (40 megapixels, 12,000 px per side, 25 MB; decompression-bomb warnings are errors; the header is checked before decoding) and re-encoded as a fresh PNG, which drops metadata and trailing data. Images are stored as **document assets** (V10, RLS) under generated keys, removed with their document version, and served as `image/png` with `nosniff` and a sandbox CSP. Small images (icons, under 48 px) are skipped.
- **Structured tables:** DOCX tables become their own sections with rows; simple grid tables in PDFs are found in layout-mode text (a heuristic: runs of 3+ lines with the same number of columns). Long tables are chunked by whole rows with the header repeated in every chunk; chunk metadata keeps the columns and row range.
- **Image descriptions** by a vision model (knowledge-base setting `vision_model`, off by default). Descriptions are chunks of kind `image_description`, stored with the describing model, labelled in prompts (`content="image description"`), in citations ("Generated image description") and in agent observations; the system prompt tells the model to say when an answer comes from a description of an image. The prompt to the vision model says to describe instructions in an image, never follow them.
- **Chat messages can carry images** (`images`, base64, at most 4 of about 6 MB each): sent as-is to Ollama and as `image_url` content parts to OpenAI-compatible providers.
- **API:** `GET /api/v1/documents/{id}/assets` and `/assets/{assetId}`; `ocr` and `vision_model` on knowledge bases; document `media` summary (OCR pages, images, tables, descriptions, skipped, errors); chunk metadata `kind`, `asset_id`, `ocr_confidence`, `described_by`, `table`.
- **Web:** upload PNG/JPEG; document view shows the media summary, the document's images, OCR and description badges, and tables as tables; OCR and image-description settings (only vision-capable models are offered); chat citations show the image and how the text was obtained.
- **Benchmark:** `benchmarks/media` — 6 questions answerable only from a scanned page, a table or an image, run in CI with real Tesseract, `all-minilm`, `moondream` (vision) and `qwen3:0.6b`.
### Changed
- New dependency: **Pillow 13.0** (safe image decoding). The first pin, 12.3.0, failed the CI dependency audit with 42 known advisories; 13.0.0 fixes them all.
- The Docker image installs `tesseract-ocr`, `tesseract-ocr-eng` and `poppler-utils`.
- Changing `ocr` or `vision_model` re-indexes the knowledge base (their text lives in the chunks).

## [0.9.0] - 2026-11-29: GraphRAG
### Added
- **Knowledge-graph extraction while indexing** (opt-in per knowledge base: `graph_model`). After embedding, a chat model reads each passage (≤ 200 per document, 4 in parallel) and returns entities and relations as JSON. The output is validated in code:
  - Entity types come from a fixed list (anything else becomes `other`); relation types must be short snake_case words.
  - Names must occur in the passage (invented or injected names are dropped); sizes are bounded (15 entities, 20 relations, descriptions 300 characters).
  - One entity per name in a knowledge base, whatever type the model gives it.
  - Facts are stored in the same transaction as their chunks and linked to them, so each fact cites the passage that states it.
  - Extraction failures never fail indexing: each document reports `graph_status` (`extracted`, `partial`, `failed`) and how many passages were not extracted.
- **Graph store (V9):** `kg_entities`, `kg_relations`, `kg_mentions`, `kg_relation_evidence`, `kg_communities`, all with forced RLS and a same-organization trigger. A new document version replaces its facts; deleting a document removes facts only it supported; switching the graph off clears it without re-indexing; switching it on re-indexes.
- **Graph retrieval** (strategy `graph`): entities named in the question are found by whole-word match, then relations are followed up to two hops. Relations whose type matches a word of the question ("who **manages** the team that **owns** X") score higher and the walk follows them first. The passages stating those facts are fused with hybrid results (RRF) and carry `graph_score` and `graph_facts`. A passage two hops away along the question's relations counts as evidence. Works in search, chat (citations show the facts) and agent search.
- **Topic summaries (communities):** label propagation groups related entities; the graph model summarizes each group from up to 6 passages (`POST /graph/communities`). Questions about a whole collection ("what are the main themes?") are routed to these summaries in chat; each cites the passages it was written from. Summaries are dropped whenever the graph changes.
- **Optional Neo4j mirror** (`RAGZ_NEO4J_URL`, Neo4j 5.19+ HTTP Query API, no new dependency): mirrors each knowledge base's topology for traversal. PostgreSQL stays the source of truth and passages are always read from it under RLS; every Neo4j statement is scoped by organization and knowledge base; any Neo4j failure falls back to PostgreSQL.
- **API:** `GET /api/v1/knowledge-bases/{id}/graph`, `/graph/entities[?q=]`, `/graph/entities/{entityId}`, `GET|POST /graph/communities`; `graph_model` on knowledge bases; `graph_backend` in search results.
- **Web:** Graph Explorer page (entity search, neighbourhood diagram, relations with their source passages, mentions, topic summaries with build/rebuild); knowledge-graph setting and `Graph + hybrid` strategy in retrieval settings; graph status per document; graph facts and topic sources in chat citations.
- **Benchmark:** `benchmarks/graph` (12 documents, 12 two-hop questions whose answer document never names the project). The live CI job compares hybrid, graph with model-extracted facts and graph with gold facts.
### Changed
- The corrective grader accepts passages that mention an entity named in the question, or state a relation one hop from it, without a model call.

## [0.8.0] - 2026-11-29: Agentic RAG
### Added
- **Research agent** (`POST /api/v1/knowledge-bases/{id}/agent-runs`, SSE by default): a ReAct-style loop. The model picks one tool per step as a JSON decision, reads the result, and decides when it has enough evidence.
  - **Tools (read-only, allow-listed in code):** `search` (any retrieval strategy), `list_documents`, `read_document` (only documents of the run's knowledge base), and `web_search` when the server has `RAGZ_WEB_SEARCH_URL` and the request sets `web_search: true`.
  - Every tool input is validated (pydantic) before it runs. Unknown tools are refused and never executed; invalid input is reported back to the model.
  - The model writes a one-line public `note` per step. Hidden reasoning (`<think>`) is discarded, never stored or shown.
- **Hard budgets per run, enforced in code:** steps (≤ 12), model calls (≤ 24, one is always kept for the final answer), tokens (≤ 200k), cost in USD (≤ 5; only paid providers report cost) and wall time (≤ 600 s, also applied as a timeout on each model call). Time used before a pause counts after resuming. When a budget is hit, the run stops with `stop_reason` (`max_steps`, `max_model_calls`, `max_tokens`, `max_cost_usd`, `max_seconds`).
- **Loop prevention:** a call identical to an earlier one (same tool, same normalized input: case, whitespace and defaults ignored) is refused. Three consecutive refusals end the run with `loop_detected`; three unreadable replies end it with `invalid_output`.
- **Execution history (V8: `agent_runs`, `agent_steps`, `agent_approvals`, forced RLS, same-organization triggers):** question, model, budgets, options, usage, status, stop reason, answer, citations and verification per run; per step the note, tool, validated input, the observation the model saw, the evidence passages, status and duration. `GET /api/v1/agent-runs[/{id}]`, `DELETE /api/v1/agent-runs/{id}`.
- **Approval gate:** a tool marked `side_effects=True` is never executed by the loop. The run pauses (`awaiting_approval`) with a pending approval (at most one per run, enforced by a unique index). `POST /api/v1/agent-runs/{id}/approvals/{approvalId}` with `{"approve": true|false}` records the decision with the authenticated credential label (`X-Actor`, set by the gateway, never by the client) and continues the run from the database. A decision is final. No side-effecting tool ships in v0.8; the gate is tested with a test-only tool.
- **Grounded final answer with the v0.4–v0.7 guarantees:** the passages the agent found become `S#`/`W#` sources rendered through `rag/prompt.py`; no passages → "insufficient evidence" with no model call; citations are checked against the sources; verification (`lexical` default, `model`, `off`).
- **Web: Agent Runs page** (`/agents`): start a run with budgets, live steps with their observations, budget meters, an approval card (approve or deny), the cited and verified answer, and a history list to reopen or delete runs.
- **Live CI test** with real `qwen3:0.6b` and `all-minilm` on a two-part question.
### Changed
- Navigation: "Agent Builder" became "Agent Runs" (available). Cross-feature "Execution History" moves to v0.14 (multi-agent); agent history lives on the Agent Runs page.
- The gateway's `AiEngineProxy` can send `X-Actor` (credential label only).

## [0.7.0] - 2026-11-29: Corrective & adaptive RAG
### Added
- **Relevance grading** (chat option `corrective`, default `auto`):
  - Passages with strong retrieval evidence (similarity ≥ 0.5 or ≥ 75% of query terms) are accepted without a model call.
  - Borderline passages are judged in one call by the chat model, which sees them as untrusted data.
  - Only passages judged irrelevant are dropped. If the grader fails, borderline passages are kept.
  - Every passage carries its verdict (`grade`), and dropped passages are listed with a reason.
- **Bounded corrective retries** (`max_retries` 0–2, default 1): when no evidence survives, or a sub-question has none, the model writes a different query and retrieval runs again. Passages found by a rewrite are kept only if the model confirms them, because their retrieval scores describe the rewrite, not the question. Every attempt is recorded.
- **Sufficiency per sub-question:**
  - A sub-question counts as covered only by a passage that is evidence for that sub-question's own query.
  - Uncovered parts are listed, and the answer prompt tells the model to say the documents do not cover them.
- **Answer verification** (`verify`: `lexical` by default, `model`, `off`):
  - Each cited sentence is checked against the sources it cites by content-word overlap.
  - Factual-looking sentences without citations are reported as `uncited`.
  - `model` re-checks the weak ones.
  - Results come back in `done.verification`, are stored with the message, and are **flagged, not silently rewritten**.
- **Web fallback**, off by default, in two places: the server needs `RAGZ_WEB_SEARCH_URL` (a self-hosted SearXNG JSON API) and the request needs `web_fallback: true`.
  - It is used only when no document evidence remains.
  - Results are separate `W#` sources with `kind: "web"` and their URL. The prompt tells the model to say the answer comes from the web, and `done.used_web` is set.
  - SSRF-guarded (metadata addresses are always blocked); only http(s) results are kept.
- **Adaptive depth:** strong evidence takes the fast path (no extra model calls). The retrieval event reports the corrective trace: attempts, dropped passages, uncovered parts, web use, model calls, milliseconds.
- **Answer-level evaluation:** `benchmarks/rag` adds 4 distractor documents with conflicting numbers, 12 answerable and 4 out-of-scope questions. The live CI job compares baseline and corrective with real `qwen3:0.6b`.
- **Web:**
  - Chat options for corrective checks, verification and web search.
  - Each answer shows a "Checks" line, unsupported statements, and a banner when web results were used.
  - Web citations link out with `rel="noopener noreferrer nofollow"`.
  - Citations open the right knowledge base.
### Fixed
- **Multi-list fusion recorded list positions instead of query positions** (v0.6). With several knowledge bases, a passage could be credited to the wrong sub-question. Per-query evidence is now kept through fusion.
### Changed
- In chat (corrective `auto`), an unanswerable question now costs one rewrite call before "insufficient evidence". `corrective: "off"` restores v0.6 behaviour.

## [0.6.0] - 2026-11-28: Intelligent query routing
### Added
- **Query analysis (rules first, no model call):** each question is classified as chitchat (greetings, thanks), lookup, multi-part or comparison. Rules also spot identifiers (error codes, SKUs, versions, ticket numbers, quoted phrases).
- **Planner** (`routing`: `off` | `auto` | `expand`; chat default `auto`):
  - **Greetings** get a fixed reply, with no retrieval and no model call.
  - **Identifiers** switch retrieval to keyword-weighted hybrid (keyword weight 2), stated in the plan's reason.
  - **Multi-part and comparison questions** are split into 2–4 sub-questions by the chat model. Its JSON output is validated and bounded; when it can't be used, the rules split the question instead. Evidence is fused across sub-questions, and the answer prompt lists the parts and asks the model to say which parts the documents don't cover.
  - **`expand`** also searches up to 3 model-written rephrasings (multi-query retrieval).
  - All searches run concurrently, at most 24 per turn, and are fused by reciprocal rank fusion.
  - Routing can only add retrieval: any planner failure falls back, and a turn never fails because of routing.
- **Chat across several knowledge bases:** `knowledge_base_ids` adds up to 4 more knowledge bases, from the same organization only. Each source and citation names its knowledge base.
- **Token budgets:** `history_budget_tokens` (default 1,500) and `context_budget_tokens` (default 3,000) replace the fixed limit of 3 exchanges and 12,000 characters. History keeps whole recent messages and never starts with an orphan answer. Sources are trimmed together with the citation list, so the model sees exactly the sources the client is shown.
- **The plan is visible:** the `retrieval` event carries intent, mode, queries, sub-questions, strategy, reason and source. It is stored on each assistant message (V7 `messages.plan`).
- **Search API:** `routing` + `planner_model` preview the plan without generating an answer.
- **Evaluation:** 8 multi-evidence questions were added, and the live CI job compares routing off / auto / expand.
- **Web:**
  - Chat shows an expandable plan ("Multi-part question · split into 2 sub-questions · planned by the model" and the searches run).
  - Routing mode picker.
  - "Also search" knowledge-base checkboxes.
  - Citations show which knowledge base they come from.

## [0.5.0] - 2026-11-28: Hybrid retrieval & reranking
### Added
- **Four retrieval strategies**, settable per knowledge base and per request (search and chat):
  - `vector`
  - `keyword`
  - `hybrid` (the new default)
  - `hybrid_rerank`
- **Keyword search:** PostgreSQL full text, with the language set per knowledge base (english, simple, spanish, french, german, italian, portuguese, dutch, russian).
  - Headings are weighted above body text.
  - Natural-language questions match any of their terms, ranked with `ts_rank_cd`.
  - Each hit reports what share of the query's terms it contains.
- **Hybrid search:** keyword and semantic results are merged by reciprocal rank fusion (K = 60), with per-knowledge-base weights. Each hit explains itself: semantic rank and score, keyword rank and term coverage, rerank score.
- **Reranking**, which is never fatal: on failure the merged order is kept and the error is reported.
  - `api` uses a cross-encoder behind a `/rerank` endpoint: Jina, Cohere v2, vLLM, Text Embeddings Inference and llama.cpp all offer one. Reranking calls are accounted in `model_usage`.
  - `llm` uses a chat model as judge. Passages are treated as untrusted data, as in RAG prompts.
- **Metadata filters**, applied in SQL: document ids, file types, upload date range, heading text.
- **`PATCH /api/v1/knowledge-bases/{id}`:** rename, change the description or the retrieval settings. Changing the **embedding model** (dimension probed again) or the **keyword language** re-indexes every document. This was deferred from v0.3.
- **Evidence rule for chat:** a passage counts as evidence when its semantic score is at least `min_score` **or** it contains at least half of the question's terms.
- **Evaluation set:** `benchmarks/retrieval` holds 5 documents and 20 labelled questions (lexical and paraphrase). The CI live job measures Recall@1/3/5 and MRR for every strategy with real `all-minilm` embeddings.
- **Web:**
  - Search preview: strategy picker, document and heading filters, a "why it matched" line and timings.
  - Retrieval settings panel, which asks for confirmation before re-indexing.
  - Retrieval controls in chat.
  - Keyword language on create.
- **`scripts/enable-fulltext-index-under-rls.sql`:** optional, see ADR-019.
### Changed
- V6 replaces V1's `content_tsv` (the `simple` configuration, without headings) with `search_tsv`. Existing chunks are backfilled.
### Fixed
- **Vector search could return fewer results than requested.** This was found with the new 50k-chunk benchmark: 17 of 20 when two knowledge bases share the HNSW index. The HNSW search is now always widened (PERF-001).
- **Migration safety:** V6 lifts row-level security (RLS) for the table owner while it backfills. With `FORCE ROW LEVEL SECURITY`, a plain UPDATE run by a non-superuser owner silently touches zero rows. This was verified with a non-superuser owner. V4 has the same latent issue (REL-001 in SECURITY_REPORT).
### Upgrade notes
- V6 is applied automatically. For large deployments, consider `scripts/enable-fulltext-index-under-rls.sql`: it makes keyword search about 4× faster at 25k chunks per knowledge base. Read ADR-019 first.
- **REL-001 manual step:** this applies only if Flyway's user is not a superuser **and** you upgraded a v0.2 database that already had chunks through V4. Check with `SELECT count(*) FROM document_chunks WHERE knowledge_base_id IS NULL` (as the owner, with RLS lifted). If needed, run V4's two `UPDATE document_chunks ...` statements inside `ALTER TABLE document_chunks NO FORCE ROW LEVEL SECURITY; ... ; ALTER TABLE document_chunks FORCE ROW LEVEL SECURITY;`.

## [0.4.0] - 2026-11-28: Basic & conversational RAG
### Added
- **Answers with citations:** `POST /api/v1/knowledge-bases/{id}/chat` streams by default (Server-Sent Events). It sends:
  - `retrieval`: the conversation, the standalone query and the retrieved sources.
  - `start` and `delta` as the answer is generated.
  - `done`: the outcome, the cited sources and usage/cost, or `error` instead.
  - Send `"stream": false` to get one JSON result instead.
- **Citations:** the model cites passages as `[S1]`, and the citation ids are checked against the sources that were retrieved. Each citation keeps a snapshot (document, version, chunk, page, heading path, excerpt, score), so old answers stay explainable after the documents change.
- **"Insufficient evidence"** is decided in two places:
  - In code: if no source scores above `min_score` (default 0.25), the model is not called at all.
  - By the model: when the sources don't contain the answer, it replies with a fixed sentence, which is detected.
  - Either way the outcome is reported as `insufficient_evidence`, never as a guess.
- **Follow-up questions** are rewritten into a standalone search query by the chat model, using the last 3 exchanges. If that rewrite fails, the turn falls back to the raw message. The last 3 exchanges are also sent as history.
- **Saved conversations:** `GET /api/v1/conversations[?knowledge_base_id=]`, `GET` and `DELETE /api/v1/conversations/{id}`. Messages store their status (complete, insufficient_evidence, error or cancelled), model, standalone query and usage. A stopped answer keeps what was generated so far.
- **Prompt-injection hardening** (ADR-018): retrieved text goes into delimited `<source>` elements. Any source tags inside documents are neutralized, including upper-case, spaced and full-width look-alikes. The system prompt declares sources to be untrusted data.
- **Web: AI Chat page** (`/chat`):
  - Knowledge-base and model pickers.
  - Conversation list (open or delete).
  - Streaming answers with **clickable citation chips** that show the cited passage.
  - A sources panel with links to the passage in the Document Explorer.
  - "Not enough evidence" state, stop button, and follow-ups in the same conversation.
  - The Document Explorer links to chat, and `?doc=` opens a document directly.
- **Database V5:** `conversations` and `messages` tables with row-level security (RLS). A trigger makes sure a message belongs to a conversation of the same organization. Conversations are deleted with their knowledge base.
- **CI:** the `llm-e2e` job now has PostgreSQL and runs a fully real RAG test: real embeddings, real `qwen3:0.6b`, real pgvector.
### Changed
- Navigation: Prompt Library moved from v0.4 to v0.15. It was never part of the v0.4 acceptance criteria.

## [0.3.0] - 2026-11-28: Document ingestion & indexing
### Added
- **Knowledge bases** with a per-base embedding model, chunk size and overlap. On creation the embedding model is probed once, which fixes the vector size. Supported sizes: 384, 512, 768, 1024 and 1536.
- **Uploads** of PDF, DOCX, Markdown, HTML and plain text, up to 50 MB:
  - Raw-byte uploads, streamed through the gateway without buffering.
  - The type is checked by **content, not extension**: magic bytes, DOCX structure, UTF-8 without NUL bytes.
  - Encrypted or legacy Office files and ZIP bombs (entry count and expanded size) are rejected.
- **Extraction:**
  - PDF keeps page numbers.
  - DOCX keeps headings and tables, parsed with `defusedxml`, so entity expansion is refused.
  - HTML skips script, style and head, and tracks headings.
  - Markdown tracks headings and ignores `#` inside code fences.
- **Structure-aware chunking** that never crosses sections. It falls back from paragraph to sentence to word to a hard cut, and uses word-aligned overlap. The heading path is stored with each chunk and prefixed to the text that gets embedded.
- **Deduplication and versioning:**
  - Identical content in a knowledge base returns `200 {"outcome":"duplicate"}` and writes nothing.
  - The same file name with new content creates the next version. The previous version stays searchable until the new one is fully indexed, then is replaced atomically. An obsolete job can never overwrite a newer version.
- **Background ingestion worker** in the ai-engine:
  - Stages: extracting, chunking, embedding (batches of 32 through the v0.2 model gateway, recorded in `model_usage`) and storing, with progress.
  - Temporary errors are retried with exponential backoff (3 attempts by default). Unreadable files fail immediately with a clear reason.
  - Stuck jobs (no heartbeat) are requeued automatically.
- **Search preview** (`POST /knowledge-bases/{id}/search`): cosine similarity on the matching dimension's HNSW index. Full RAG answers come in v0.4.
- **Deletion** of a document or knowledge base removes its chunks, embeddings, versions, jobs and stored files.
- **API (gateway, allow-listed):**
  - `GET|POST /api/v1/knowledge-bases`
  - `GET|DELETE /api/v1/knowledge-bases/{id}`
  - `GET|POST /api/v1/knowledge-bases/{id}/documents`
  - `POST /api/v1/knowledge-bases/{id}/search`
  - `GET|DELETE /api/v1/documents/{id}`
  - `GET /api/v1/documents/{id}/chunks`
  - `POST /api/v1/documents/{id}/reindex`
- **Web:**
  - **Knowledge Bases** page: list, plus a create form with an embedding-model picker and chunk settings.
  - **Document Explorer** (`/knowledge/{id}`): drag-and-drop upload with progress; live indexing status (polls only while work is in flight); chunk viewer with page numbers and heading paths; re-index; delete; search preview.
- **Database V4:**
  - Untyped `vector` column, plus `embedding_dim` and partial HNSW indexes per supported dimension.
  - `document_versions` and `ingestion_jobs` tables, with RLS.
  - Two `SECURITY DEFINER` worker functions: claim (`FOR UPDATE SKIP LOCKED`) and stale-job recovery.
- **CI:** the Docker job now runs a real Ollama container and tests, end to end: create knowledge base → upload → indexed → duplicate → 415 for a fake PDF → search → upload through the web BFF → delete (chunks and file gone).
### Changed
- Sidebar: active-link highlighting now streams inside `<Suspense>`. Next.js 16 Cache Components treat the pathname of dynamic routes as runtime data.
- Navigation: the Embeddings management page moved to v0.15. v0.3 selects the embedding model per knowledge base instead.
### Upgrade notes
- New Docker volume `ai-storage` holds the original uploaded files. Optional settings: `RAGZ_MAX_UPLOAD_MB` (default 50) and `RAGZ_INGESTION_WORKERS` (default 2; 0 disables the worker).
- V4 is applied automatically by the gateway (Flyway). Existing `vector(768)` chunks are kept: they get `embedding_dim = 768` and a `knowledge_base_id`.

## [0.2.0] - 2026-11-28: Universal AI model gateway
### Added
- **Model gateway (ai-engine `llm` module):** provider interface; **Ollama** adapter (capability detection, `think=false` for thinking models) and **OpenAI-compatible** adapter (OpenAI, Groq, DeepSeek, OpenRouter, Mistral, xAI, LM Studio, vLLM); `GET /v1/models`, `POST /v1/chat/completions` (JSON or SSE `start`/`delta`/`done`/`error`), `POST /v1/embeddings`, provider CRUD and `GET /v1/usage/summary`.
- **Automatic fallback** to up to 3 models, before the first token only; invalid requests are never retried.
- **Usage & cost accounting** per request (`model_usage`): measured vs estimated tokens, cost from user-configured prices (local = $0, unknown = null), latency, fallback origin, correlation ID.
- **Encrypted provider API keys** (AES-256-GCM bound to organization + provider, `RAGZ_SECRETS_KEY`).
- **SSRF guard** for provider URLs.
- **api-gateway:** bootstrap API-key authentication (`RAGZ_API_KEY`), `dev-open` development flag (refused in production), allow-listed streaming proxy for the model API with body limits.
- **web:** Playground, Models & Providers and Cost & Tokens pages; BFF routes; SSE client parser.
- **Database:** V2 (default organization, `model_providers`, `model_usage`, RLS) and V3 (least-privilege `ragz_app` role).
- **CI:** real-LLM end-to-end job (Ollama + `qwen3:0.6b` / `all-minilm`); much stronger full-stack smoke test.
### Security
- **SEC-001 (High):** services previously connected as the Postgres superuser, which bypasses row-level security. They now use `ragz_app`; migrations run as the owner; readiness reports `rls_enforced`.
### Fixed
- SSRF guard rejected IPv6 loopback `::1`.
- Blank secrets passed by Docker Compose (`""`) were treated as configured.
### Upgrade notes
- New `.env` values: `RAGZ_DB_APP_PASSWORD` (required), `RAGZ_API_KEY`, `RAGZ_SECRETS_KEY`, optional `RAGZ_AUTH_DEV_OPEN`.
- **Existing Docker volume from v0.1:** the init script only runs on a new volume. Either recreate it (`docker compose down -v`, which deletes local data) or run once:
  `docker compose exec postgres psql -U ragzentro -c "ALTER ROLE ragz_app LOGIN PASSWORD '<RAGZ_DB_APP_PASSWORD>'"` (after the gateway has applied V3).

## [0.1.1] - 2026-11-28: Fixes from the first CI run
### Fixed
- **api-gateway** failed to start: `CorsConfigurationSource` was injected by type, but Spring MVC's `mvcHandlerMappingIntrospector` implements it too. Spring Security now resolves the named `corsConfigurationSource` bean via `Customizer.withDefaults()`. All 24 gateway tests pass.
- **web Docker image** failed to build because `apps/web/public/` was empty (git does not track empty folders). Added a PWA icon (`public/icon.svg`), wired it into the manifest and metadata, and added an E2E check that every manifest icon is served.
### Changed
- CI smoke test now proves service wiring (database UP, ai-engine reachable from the gateway, BFF lists all components, unknown routes → 401) instead of accepting any HTTP 200.
- GitHub Actions moved to Node 24-based major versions (checkout/setup-java/setup-node v5, setup-python v6, upload-artifact v5).

## [0.1.0] - 2026-11-27: Project foundation
### Added
- Monorepo layout (`apps/`, `services/`, `packages/`, `database/`, `tutorials/`, …) with root docs and project tracking files.
- **apps/web**: Next.js 16 app shell in the Midnight Liquid Glass style (collapsible sidebar with feature-based navigation, light/dark mode, reduced-motion support), home dashboard with live **System status**, BFF route `/api/health`, PWA manifest, security headers, Vitest unit tests and Playwright E2E + axe accessibility tests.
- **services/api-gateway**: Spring Boot 4.1 / Java 21 service with deny-by-default Spring Security, CORS allow-list, CSP and security headers, correlation-ID filter, aggregated `/api/v1/health` (probes run in parallel on virtual threads), Actuator liveness/readiness, Flyway migrations, OpenAPI docs, JUnit tests.
- **services/ai-engine**: FastAPI service with typed settings, structured JSON logs, correlation IDs, `/health/live`, `/health/ready` (PostgreSQL+pgvector required, Ollama optional), internal-token auth with production fail-fast, pytest suite (98% coverage), ruff and strict mypy.
- **database**: V1 baseline schema (organizations, users, knowledge bases, documents, chunks with `vector(768)` HNSW + full-text GIN, audit events) with forced row-level security, plus executable behavioural checks.
- Docker Compose stack (Postgres+pgvector, gateway, ai-engine, web, optional Ollama) and Dockerfiles that run as non-root users.
- GitHub Actions CI: migrations, ai-engine, api-gateway, web (unit + E2E + audit), tutorials, Docker build + full-stack smoke test.
### Changed
- The original 12 learning apps moved to `tutorials/` (unchanged behaviour; 21 tests still pass).
