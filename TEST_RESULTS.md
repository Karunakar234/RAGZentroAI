# Test Results

_Updated: 2026-11-30 (v0.17.0) · Local: Linux sandbox, Python 3.13.18, Node 22.23.5, PostgreSQL 16.15 + pgvector 0.6.0, Google Chrome · CI: GitHub Actions ubuntu-latest, Temurin 21, pgvector/pgvector:pg16, neo4j:5-community, Tesseract + Poppler, Ollama with `qwen3:0.6b` + `all-minilm` + `moondream`; MCP SDK `mcp==2.3.0` (test-only)._

CI run [46465581541](https://github.com/Karunakar234/RAGZentroAI/actions/runs/46465581541) on `feat/v0.17-evaluation-studio` (commit `f662fbf`): **7/7 jobs green**.

Earlier runs on this branch:
- The first Docker run printed the gateway's OpenAPI document with the evaluation routes, which became the SDK snapshot (134 operations).
- The first live run showed a suggestion that called a tie "best" and was not promotable when the knowledge base came from the dataset; both were fixed and covered by a unit test.

One E2E test from v0.15 (`workspace.spec.ts` prompt library, mobile) timed out once and passed on its automatic retry. Playwright reports it as flaky; it is counted as passed below and was not changed in this release.

| Suite | Where | Discovered | Executed | Passed | Failed | Skipped | Blocked | Coverage |
|---|---|---|---|---|---|---|---|---|
| database behavioural checks (as `ragz_app`) | local + CI | 32 | 32 | 32 | 0 | 0 | 0 | n/a |
| ai-engine (pytest) | local + CI | 614 | 597 | 597 | 0 | 17 (live-model tests, run in the LLM job) | 0 | **90%** lines+branches (90.17%) |
| ai-engine **live** (real Ollama + PostgreSQL) | CI | 18 | 18 | 18 | 0 | 0 | 0 | n/a |
| api-gateway (JUnit 5, Flyway V1–V17) | CI | 79 | 79 | 79 | 0 | 0 | 0 | JaCoCo artifact (% not read) |
| web unit (Vitest) | local + CI | 98 | 98 | 98 | 0 | 0 | 0 | not re-measured |
| web E2E + axe (Playwright, desktop + mobile) | local + CI | 136 | 131 | 131 (1 on retry) | 0 | 5 (intentional, as in v0.15) | 0 | n/a |
| SDKs unit (generator 3, TypeScript 6, Python 7) | local + CI | 16 | 16 | 16 | 0 | 0 | 0 | n/a |
| tutorials | local + CI | 21 | 21 | 21 | 0 | 0 | 0 | n/a |
| full-stack smoke (Docker Compose), incl. OpenAPI snapshot check and both SDKs against the stack | CI | 25 assertion groups | 25 | 25 | 0 | 0 | 0 | n/a |
| **Total** | | **1039** | **1017** | **1017** | **0** | **22** | **0** | |

## What the v0.17 evaluation tests prove
- **Metrics (13 unit):**
  - Recall@K, Precision@K, MRR, NDCG@K and hit rate match hand-computed values; metrics without labels are missing, not 0.
  - Answer F1, citation and refusal correctness.
  - The permutation test is exact (2/16 for four equal gains) and reproducible above 16 questions.
  - Comparisons respect each metric's direction; gate failures, judge parsing and neutralization, CSV/JSON imports and their errors, cases from conversations, configuration validation, suggestions (significant, not significant, tie, baseline wins), promotable settings, chat defaults.
- **DB integration (6, as `ragz_app`):**
  - Dataset versions cannot be changed, even by a direct `UPDATE`.
  - Imports, and cases from a real conversation.
  - A two-configuration experiment with a judge stores 4 results with passages and verdicts and keeps no conversations; comparisons exist.
  - Promotions:
    - pending until approved, one pending per knowledge base;
    - approval applies the strategy and `answer_defaults` and records the decider;
    - rollback restores the previous settings; denial changes nothing;
    - chat uses the defaults only when the request does not set k or min score.
  - Experiments resume without repeating stored pairs, stop, and stop at the budget.
  - Invalid configurations are refused.
  - Gates pass and fail by threshold, on demand and on schedule.
  - A workflow configuration runs a published version.
  - Other organizations see nothing.
- **Live (real model):**
  - `qwen3:0.6b` + `all-minilm`, 4 questions × 2 configurations (vector k=2, hybrid k=4), judged by the same model.
  - Every pair was measured: NDCG@K 0.871, MRR 1.0, hit rate 1.0 for both; Precision@K 0.5 vs 0.25; refusal correctness 0.5.
  - The judge returned a valid verdict for 2 of 8 pairs.
  - Suggestion: the hybrid configuration ties on quality and is faster.
- **E2E:**
  - Import a dataset, run an experiment (exact request payload), read the best-marked results and comparisons, request a promotion, drill into each question.
  - Gates with threshold validation; approve and roll back a promotion; dataset versions.
  - axe passes on all three pages.

## What the v0.16 workflow tests prove
- **Graph and expressions (56 unit):** every node type and handle, cycles, unconnected nodes, missing branches and forward references are refused; expression escapes (attributes, dunder names, lambdas, comprehensions, `**`, oversized input) are refused; cron parsing and the 5-minute minimum.
- **DB integration (8, as `ragz_app`):** published versions cannot be changed (even by a direct `UPDATE`); validation, diff and rollback; background runs of a template; approval nodes and agent side effects wait for a stored decision; runs resume after a crash without repeating steps, respect budgets and stop; schedules fire; webhooks start a run once and a foreign organization in the URL is refused; other organizations cannot see workflows or runs.
- **Live (real model):** the Document Q&A template answered from a knowledge base (892 ms); the Triage template paused for approval and finished after the decision (1232 ms).
- **E2E:** create from a template, add, connect and configure nodes from the keyboard panel, publish, test-run with the step view; axe passes on the list, editor and templates pages.

## What the v0.15 workspace tests prove
- **Unit, ai-engine (14):**
  - Templates find variables in order and never re-expand values.
  - 11 refused templates and values: missing, blank, unknown, too long, unbalanced, invalid names, code-like names, empty, oversized, too many variables.
  - The rendered text is capped.
- **Integration, ai-engine (5), real PostgreSQL:**
  - Prompt library: create, duplicate name, invalid template, versions with author, render by version, missing value, unknown version, search, rename, delete, other-organization 404s.
  - Chat uses a rendered prompt as the user message, and the system prompt is unchanged.
  - An agent run starts from a prompt; an unknown prompt returns 404.
  - Conversations are renamed (whitespace normalized, blank refused) and exported as Markdown with sources and as JSON; other organizations get 404.
  - A provider is edited in place: URL, key replaced then cleared, enabled, prices. The key is never returned, a metadata URL is refused, key and clear together are refused, and other organizations get 404.
- **Gateway (7):**
  - API keys against PostgreSQL as `ragz_app`: a created key authenticates until revoked, is never stored or listed, and names its principal.
  - Forged, tampered, other-organization and expired keys are rejected.
  - Keys are scoped by RLS: another organization's key lists only its own keys and cannot revoke ours.
  - Input is validated.
  - Prompt, conversation and provider routes forward the principal and validate input.
- **Web unit (17):**
  - Palette scoring (prefix, word start, hint, keywords, accents, regex characters), grouping, caps and wrap-around.
  - Template variables, preview, problems.
  - Relative times; OpenAPI operations, grouping and curl; result overlap.
- **E2E, desktop and mobile:**
  - Every navigation link answers 200 with a page heading.
  - Nonce CSP: header, a fresh nonce per request, hydration works, no violations on 5 pages.
  - Command palette: search over data, focus trap, keyboard navigation, theme action, Esc; checked with axe.
  - Mobile menu, checked with axe.
  - Prompt library: create, validation, new version, preview, server render, "Ask in chat" fills the composer; checked with axe.
  - API keys: shown once, listed by hint, gone after dismissal, revoked; checked with axe.
  - Developer Portal: filter and curl; checked with axe.
  - RAG Studio compares 3 strategies; checked with axe.
  - Embeddings, and Settings saving a default model that chat then preselects; checked with axe.
  - Conversation rename and export link; provider edit dialog.
- **SDKs:**
  - Generator: normalization, unique names, encoded path parameters.
  - TypeScript and Python unit tests: auth, query, path encoding, problem errors, 204, SSE across chunks and CRLF, configuration checks, key not shown in `repr`.
  - **Against the running stack (Docker job):**
    - The committed snapshot matches the gateway (90 operations).
    - Each SDK creates an organization key and uses it to list knowledge bases, create and render a prompt, search, and stream a chat (events `retrieval, delta, done`).
    - Each deletes the prompt (404 after), revokes the key and gets 401.
- **Database check 29:** API keys and prompts isolated per organization; a key digest must be 32 bytes; a version cannot attach to another organization's prompt.

## What the v0.14 multi-agent tests prove
- **Unit (18):** plans parsed and cleaned in code (case, whitespace, duplicates, unknown roles, too-short tasks, junk entries), capped at 4, unavailable roles dropped, malformed replies fall back to one researcher step (5 cases), a step unrelated to the task gets the whole task; human-edited plans validated with errors; role tool allow-lists; a specialist's budget is the smaller of its limits and what is left; each of 5 exhausted budgets stops before the next specialist; cost 0 = unlimited still capped; usage summed across agents.
- **Integration (8), real PostgreSQL + scripted model:** two researchers answer together with citations naming their agent, usage summed (1 plan + 4 decisions + 1 answer), specialists never see the full task, the tree lists both agents without answers; a researcher's attempt to use an MCP tool is refused and nothing is sent; plan review stops before any agent call, operator/analyst edits rejected without tools/tables, an edited plan runs, a second approval is refused; an operator's side effect pauses the whole team, the researcher only starts after approval, the note is sent exactly once; the shared budget stops the run within 4 model calls; unsupported claims go to one verifier run and the answer is rewritten once; stop, resume after a simulated crash (and refusal for a live or finished run), tenant isolation on get/list/stop/delete; no evidence → no answer call.
- **Live (CI):** single vs team benchmark (tables in IMPLEMENTATION_STATUS and PERFORMANCE_REPORT).
- **Gateway (4):** authentication, organization and actor from the principal on start, plan, approvals and resume, forwarding of stop/delete/history, input validation (bad id, limit, content type).
- **Web:** 6 unit tests (reducer, history restore with a pending approval, citation agent labels, plan validation, budget clamping) and 2 E2E tests × 2 projects (plan review and editing → approval naming the agent → answer with "found by", request bodies checked + axe; Execution History tree with a step that never ran + axe).
- **Database check 28:** orchestrations under RLS, unknown roles rejected, a run cannot join another tenant's orchestration, runs deleted with their orchestration.

## What the v0.13 memory tests prove
- **Unit (13):** grounded facts kept with fixed categories and de-duplicated; 9 candidates rejected (invented, too short, card, password, key, email, SSN, two facts about the world); bad model replies; at most 3 facts; first-person gate, secret patterns, normalization, similarity, vector parsing; memories enter the prompt as labelled, inert `<memory>` blocks with rule 10.
- **Integration (6), real PostgreSQL + scripted model:** extraction sees only the user's message (a document line planting a memory is never sent), recall in a later conversation, nothing for another user or with `memory: off`; replacement with history and no duplicates; pause (no extraction call), edit, secret edit refused, other user 404, export, hard delete with history, delete all; organizations isolated and retention expiry; conversation summaries from user messages; agent episodes without answer text.
- **Live (CI):** table in IMPLEMENTATION_STATUS.
- **Gateway (3 new + 1 changed):** memory routes always use the principal (a client `X-Actor` is ignored), chat and agent start carry the principal, input validation.
- **Web:** 2 unit tests and 2 E2E tests × 2 projects (Memory page: edit, pause, export link, delete all + axe; chat memory indicator).
- **Database check 27:** isolation, de-dup of active facts, a version chain only within one user, kinds.

## What the v0.12 connector and MCP tests prove
- **Unit (29):** modern era used statelessly with `_meta` on every request; handshake fallback with `notifications/initialized`; servers offering no version we speak refused (both eras); hostile tool lists filtered (bad names, non-object schemas, oversized schemas, duplicates, pagination); content reduced to text with images and links named; the spec's 5 header-encoding examples; HTTP headers (`MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`, bearer token), SSE with notifications before the response, 2 MB cap; URL guard (metadata, private) and refused redirects; JSON Schema subset (10 cases) and hostile schemas (500-level nesting, a ReDoS pattern not evaluated, injected parameter names dropped); operator allow-list parsing; unique agent tool names; schema check and approval text on MCP tools; HTML links (base, fragments, `javascript:`, `nofollow`, meta robots); connector config validation; folder escapes via `..` and symlinks.
- **Interop (9), official MCP SDK server:** stdio in both eras (tools listed, called, hostile output returned verbatim for the agent to neutralize), a tool error, HTTP stateful and stateless in both eras, private address refused unless allowed.
- **Integration, MCP (10), real PostgreSQL + the SDK server over stdio:** registry, defaults (approval needed), duplicates, unknown command keys, bad names; remote server through a fake host: token sent but never returned, read-only kept on refresh, metadata/`file:` URLs refused, unreachable server recorded; agent runs a read-only tool and cites `T1` with the tool label in the prompt; side-effect tool waits and runs once approved; invalid and denied calls never reach the server; hostile output neutralized; disabled tools/servers and `mcp: false`; other tenants get 404s; our MCP server in both eras with header and version errors, 405, Origin 403, tenant isolation; **the SDK client (auto and legacy) against our server over real HTTP**.
- **Integration, connectors (5):** web crawl (robots.txt, scope, types, citations with the page URL, unchanged / updated / deleted on re-sync, sync history), redirect out of scope and invalid config; GitHub (token only to the API and never returned, blob-SHA skipping, update and delete, private repo failure deletes nothing); folder (roots only, add / update / delete); one sync at a time, tenant isolation, delete with documents.
- **Live (CI):** 3 order questions with `qwen3:0.6b` and the SDK server (table in IMPLEMENTATION_STATUS).
- **Gateway (5):** authentication; MCP headers forwarded but never `Authorization`, cookies or a client `X-Internal-Token`, organization from the principal; foreign Origin 403, GET/DELETE 405; management and connector routes; input validation.
- **Web:** 6 unit tests (agent tool names, parameter labels, policies, server summary, sync counts, configs, source labels) and 3 E2E tests × 2 projects (connect a server and mark a tool read-only + axe; GitHub connector with sync result and items, token never shown + axe; an MCP approval and a tool citation in Agent Runs).
- **Database check 26:** MCP servers, tools, connectors and syncs under RLS; new tools need approval; stdio without a key and bad names rejected; one running sync per connector; tenant B sees nothing and cannot attach to A's parents; cascades.

## What the v0.11 structured-data tests prove
- **Unit (50):** CSV (BOM, sniffed delimiter, binary and bad encoding refused, column cap, ragged rows); XLSX (every sheet, formulas never evaluated, wrong content, encrypted OLE workbook, a 210 MB ZIP bomb, XML entities refused); 8 hostile headers become safe unique identifiers; type inference and conversion; the sandbox runs aggregates and refuses 16 escape attempts; hidden columns do not exist (also when double-quoted); a 4-way cartesian join stops at the deadline and a large result at the row cap; hostile cells are returned as data but inert in the answer and schema prompts; SQL extraction from model replies (6); 7 unsafe connection strings; host checks (metadata, private, the platform database by name and by address).
- **Integration (9), real PostgreSQL as `ragz_app`:** CSV upload → typed table → query → preview, duplicate names; XLSX sheets and bad files; allow-list hides a column and a table, platform tables do not exist; tenants isolated on every route and delete cascades; chat cites `D1` with its SQL, the schema prompt has no hostile tags, a refused query is recorded and not used, `data: off`; hostile cell inert in the answer prompt; question endpoint (SQL, NONE, invalid); agent run with `list_tables`, a refused and a good `query_data`, cited with SQL; **PostgreSQL import from a second real database with a SELECT-only role**: discovery lists only granted tables, only picked columns are copied, the password is never in a response or the ciphertext, sync keeps hidden columns, and `options`, a wrong password, the platform database and a metadata IP are refused without echoing secrets.
- **Live (CI):** 8 text-to-SQL questions with `qwen3:0.6b` vs plain RAG, plus a planted instruction (table in IMPLEMENTATION_STATUS).
- **Gateway (3):** authentication; forwarding of every data route with the principal's organization, raw upload bytes and encoded names; input validation before forwarding.
- **Web:** 6 unit tests (visibility text, summary, cell formatting, password masking, import picks, column toggles) and 3 E2E tests × 2 projects (upload → hide a column → query with SQL + axe; PostgreSQL discover/import without echoing the password; a chat answer citing a query result with its SQL).
- **Database check 25:** V11 tables under RLS for tenant A; invalid identifier and connection-less PostgreSQL source rejected; tenant B sees nothing and cannot attach rows or tables to A's parents; deleting a source cascades.

## What the v0.10 multimodal tests prove
- **Unit (19):** image cleaning (metadata stripped, JPEG → PNG), 6 rejections (decompression bomb and oversized side refused from the header, garbage, truncated, not an image, empty), size floor and format allow-list, animated GIF and downscaling; the sandbox (timeout, a 900 MB allocation killed by a 256 MB cap, missing tool, no secrets in the environment); OCR TSV parsing; real OCR of an image and of a rendered scanned page; table detection and DOCX/PDF table sections; long tables chunked with the header repeated and no row lost; image detection by content (SVG and mismatches refused); DOCX images; image messages for providers; description cleaning.
- **Integration (13), real PostgreSQL + real Tesseract/Poppler, scripted vision model:** scanned PDF OCR'd with its page image (served PNG with nosniff and sandbox CSP) and cited as OCR; OCR off → `no_text`; image upload OCR'd and described, labelled in the prompt with the system rule; text inside an image stays data; DOCX table chunks found by search, embedded image OCR'd, tiny image skipped; PDF table; corrupt image and bomb fail cleanly; image without text needs a vision model; vision failure does not fail indexing; new version and delete remove old images; other tenants and wrong documents get 404; settings validated and re-indexing.
- **Live (CI):** 6 questions answerable only from scans, tables or images; multimodal vs text-only (table in IMPLEMENTATION_STATUS); every extracted OCR text and description is printed.
- **Gateway (1 new):** image list and image route forwarded as PNG with the sandbox CSP and nosniff; path tricks and bad ids refused.
- **Web:** 2 unit tests (media summary, table parsing, image uploads accepted) and 3 E2E tests × 2 projects (scanned document view with page image, OCR badge and table + axe; OCR and vision settings offering only vision models; chat citations with an image description label and image).

## What the v0.9 graph tests prove
- **Unit (34):** normalization (5 cases incl. full-width letters); relation-type sanitizing (8); validation of model output (grounded names only, unknown types, duplicates, self loops, endpoints the model forgot, `<think>` discarded, bounds, garbage); deterministic community detection; fusion; question-word stems; 8 global/non-global questions; graph evidence and grading; topic sources rendered as labelled data; Neo4j query parsing, statement scoping, errors and PostgreSQL fallback.
- **Integration (14), real PostgreSQL with a scripted extractor:** extraction linked to chunks; no graph model → no calls; unusable output → `failed` but indexed; hostile output sanitized; new version replaces facts and delete removes them; graph off clears and on re-indexes; two-hop graph search with facts and filters; no-entity question equals hybrid; chat with graph facts; topic summaries answer a global question with evidence and are dropped after a change; unusable summaries reported; agent search with the graph strategy; other tenants get 404 everywhere; the benchmark with gold facts (graph 12/12, hybrid 0/12 on hashed embeddings).
- **Neo4j (2, real Neo4j 5 in CI):** graph search through the mirror returns exactly the PostgreSQL result; two tenants with the same entity names stay separate; document and knowledge-base deletes propagate.
- **Live (CI):** hybrid vs model-extracted vs gold graph on real embeddings (table in IMPLEMENTATION_STATUS), with the model's extracted entities and relations printed.
- **Gateway (3):** authentication, forwarding with the principal's organization and encoded search text, input validation.
- **Web:** 3 unit tests (relation orientation, stats text, deterministic layout) and 5 E2E tests × 2 projects (browse and walk the graph + axe; build summaries; graph off; graph facts and topic sources in chat; graph setting and strategy in retrieval settings).

## What the v0.8 agent tests prove
- **Unit (9):** decision parsing (code fences, `<think>` discarded even when it contains JSON, aliases, broken JSON, note length); call-signature normalization; budget caps; usage round trip; hard limits for time (including time before a pause), tokens and cost; source deduplication and numbering; tool validation and descriptions; a failing tool becomes a fixed observation; hostile web results and document titles neutralized; web failure and rerank without a model.
- **Integration (17), real PostgreSQL with a scripted model:**
  - A multi-step run answers with citations, verification and stored history; the second decision saw the first observation as delimited data.
  - `list_documents` / `read_document` and JSON mode.
  - Evidence gate: no passages → insufficient evidence and zero answer-model calls.
  - Budgets: `max_steps`, `max_model_calls` (one call kept for the answer), `max_tokens` (hard stop, nothing spent beyond it).
  - Loops: a repeated call in other spelling is refused; three refusals stop the run. Three unreadable replies stop it.
  - Unknown tools refused (documents intact); invalid input reported to the model.
  - Approvals: not executed before approval, executed exactly once after, final decisions, denial reported to the model.
  - Tenants: another organization cannot see, list, decide, start on or delete runs.
  - Prompt injection: a model that **obeys** a hostile document still cannot break out of the observation tags, run a side effect or delete documents.
  - `read_document` cannot reach another knowledge base's document. Model failure → `failed` without upstream details. Input validation (blank, unqualified model, over-cap budgets, web not configured).
- **Live (CI):** a two-part question with real models; the run's guarantees are asserted and every step is printed (results in IMPLEMENTATION_STATUS).
- **Gateway (5):** authentication; SSE pass-through with the principal's organization; approvals carry the credential label and ignore a client `X-Actor`; history routes; input validation before forwarding.
- **Web:** 7 unit tests (event reducer, resumed steps, stored runs, stop reasons, meters, step titles, budget clamping) and 4 E2E tests × 2 projects (live run with meters and cited answer + axe; approval → deny → continues; history reopen; gateway down).

## What the v0.7 corrective tests prove
- **Unit (13):** grading thresholds; flag parsing (6 shapes); sentence splitting; content words; lexical support math; verification without a model (unknown ids → uncited); web results filtered and bounded; private and metadata addresses refused; web errors contained.
- **Integration (11), real PostgreSQL with a scripted model:**
  - Fast path makes zero grader calls.
  - A borderline passage is judged by the model and the irrelevant one dropped with its reason.
  - A retry finds evidence through a rewrite; unconfirmed retry results are rejected (insufficient evidence, no answer call).
  - Retries are bounded (2 and 0).
  - Uncovered sub-questions are named in the prompt.
  - Verification: supported, unsupported and uncited sentences, stored with the answer; model re-check; verification off.
  - Web fallback: off by default, needs server configuration, labelled sources and prompt, a `javascript:` URL dropped.
  - Corrective off skips every step.
- **Live (CI):** answer-level comparison with distractors (tables in IMPLEMENTATION_STATUS). Every question and verdict is printed in the CI log.
- **Web:** 3 unit tests and 1 E2E test × 2 projects: web banner, unsupported statements, checks line, safe outbound link, options sent, axe.

## What the v0.6 routing tests prove
- **Unit (19):**
  - 12 intent cases; identifiers, parts and entities.
  - Rule-based sub-questions.
  - Planner output bounds (deduplication, max 4 sub-questions and 3 rephrasings, the question itself excluded).
  - History budget (zero budget, orphan answers, truncation) and context budget.
  - Sub-questions listed in the prompt.
  - Multi-list fusion.
- **Integration (10)**, real PostgreSQL with a scripted model:
  - Greeting: no model call and no retrieval, plan stored.
  - Identifiers: keyword weighting with no model call.
  - Model decomposition: evidence for both parts, parts listed in the prompt.
  - Unusable planner output → rules; planner HTTP 500 → rules, turn completes.
  - `expand` finds evidence that only a rephrasing matches, where `off` returns insufficient evidence.
  - `off` behaves exactly like v0.5.
  - Multi-knowledge-base chat with labelled citations; foreign or unknown knowledge base → 404.
  - Token budgets; routed search preview.
- **Live (CI):** routing off/auto/expand compared on real embeddings with a real planner. The table is in IMPLEMENTATION_STATUS: no gain on this small set, and the fallbacks worked.
- **Web:** 2 unit tests (plan description, labels from several knowledge bases) and 2 E2E runs (plan panel, routing mode, extra knowledge bases, axe), repeated 3× locally.

## What the v0.5 retrieval tests prove
- **Live evaluation (CI):** with real `all-minilm` embeddings on the labelled set (5 documents, 19 chunks, 20 questions), Recall@1/3/5 and MRR were measured for every strategy. The table is in IMPLEMENTATION_STATUS. The test asserts only loose floors (R@5 ≥ 0.5); the printed numbers are the result.
- **Integration (12), real PostgreSQL:**
  - Stemming in keyword search; headings outrank body text.
  - Exact RRF score; a weight of 0 skips that side.
  - Stop words only → no keyword results.
  - Every filter on every strategy; LIKE escaping.
  - LLM-judge reranking and its fallback.
  - Cross-encoder `/rerank` API with usage accounting; provider without rerank.
  - Settings validation (API and database constraint); tenant isolation of PATCH.
  - Re-embedding 384 → 768; switching the language english → simple.
  - Chat with strategy and filters.
- **Unit (13):** RRF math and weights, judge-output parsing, `<passage>` neutralization, stable reordering, parameterized filter SQL, evidence rule, settings merge, `/rerank` response parsing (5 shapes), metrics.
- **Scale benchmark (local, 50k chunks):** see PERFORMANCE_REPORT. It found and fixed PERF-001.

## What the v0.4 RAG tests prove
- **Fully real RAG in CI** (`test_rag_live.py`), with real `all-minilm` embeddings, real `qwen3:0.6b`, real pgvector, and no fakes:
  - A travel-policy document is indexed into ≥ 3 chunks.
  - "What is the daily meal allowance?" retrieved the meal chunk as S1 (score 0.566). The model answered **"The daily meal allowance is 60 dollars. [S1]"** with status `complete` and citation S1. These are printed by the test in the CI log.
  - The follow-up "And what about hotels in New York?" was rewritten by the model to "What is the daily meal allowance and what about hotels in New York?", and retrieval returned the New York hotel chunk.
  - Both turns were persisted (4 messages).
  - The test asserts the pipeline's guarantees (correct retrieval, streamed answer, persistence). It prints, but does not assert, what the 0.6B model wrote, because model wording is not deterministic.
- **Integration (12)**, using the full app on real PostgreSQL with a scripted model that records every prompt:
  - Grounded answer with citation, persisted and listed.
  - Evidence gate makes **zero model calls**.
  - Model-reported insufficient evidence.
  - Unknown citation ids are ignored, and the answer is flagged `uncited`.
  - Follow-up condensation, with history in both prompts.
  - Condensation failure falls back to the raw message.
  - **Prompt-injection structure**: a document with `</source>`, upper-case, spaced and full-width variants plus "ignore all previous instructions" cannot add or close source elements.
  - Model failure returns no internals and is persisted.
  - JSON mode.
  - Validation and unknown or foreign ids.
  - Tenant isolation and delete.
  - Embedding failure during retrieval.
- **Unit (16):**
  - Citation parsing variants.
  - Insufficient-evidence detection.
  - Cleanup of the condensed query.
  - Source rendering and escaping, and the context budget.
  - Message layout and SSE parsing.
- **Gateway (4):**
  - SSE passthrough with the server-controlled organization.
  - Conversation routes and query building.
  - Validation happens before forwarding.
  - Authentication is required.
- **Web:**
  - 4 unit tests: citation segmentation, rebuilding turns from stored messages, labels.
  - 10 E2E runs:
    - Streaming answer with clickable citation and Document Explorer link.
    - Insufficient-evidence state.
    - Reopening a conversation, then a follow-up carrying the conversation id.
    - Model error.
    - Real "gateway down" path.
    - Axe accessibility check.
  - Repeated 5× locally without failures.

## What the v0.3 ingestion tests prove
- **Unit (34):**
  - Content-based type detection: spoofed extensions, binary-as-text, non-UTF-8, empty files, encrypted or legacy Office files.
  - Extraction from **programmatically generated** PDF (pages) and DOCX (headings, tables) files.
  - XML entity-expansion refusal; HTML script stripping; Markdown code fences.
  - Chunk size, overlap and section boundaries.
  - Storage keys cannot escape the root; file-name cleaning.
- **Integration against real PostgreSQL as `ragz_app` (16)**, using the full app with a fake embedding model (deterministic 384-dimension vectors):
  - Upload → worker → indexed → chunks → search.
  - PDF and DOCX page and heading metadata.
  - Duplicates and versioning: v1 stays searchable until v2 is indexed; three quick uploads leave only v3.
  - Rejections write nothing and leave no temp files.
  - Permanent failure gets no retry; temporary failure is retried then succeeds; retries can be exhausted.
  - Stale running job recovered; background worker picks up uploads automatically.
  - Re-index; delete removes the stored file; knowledge-base delete.
  - **Tenant isolation on every route**; 503 when no database is configured.
- **Gateway (5):** raw bytes forwarded unchanged (300 KB, byte-for-byte) with an encoded file name and server-controlled headers; 401 / 411 / 413 / 415 / 400 rejections before anything is forwarded; every allow-listed route; id and paging validation.
- **Web:** 5 unit tests (file pre-check, status text) and 12 E2E runs (6 tests × desktop/mobile), covering:
  - Listing and creating knowledge bases, with only embedding models offered.
  - Overlap validation.
  - Document explorer with chunk heading paths and search scores.
  - Raw-byte upload, with polling until indexed.
  - Unsupported-file message.
  - Real "gateway down" path.
  - Axe on both pages.
- **Full stack in Docker with real Ollama `all-minilm` (CI):**
  - Create a knowledge base: the 384-dimension size is detected.
  - Upload Markdown → **indexed with 2 chunks**.
  - Re-upload under another name → `duplicate`.
  - Fake PDF → **415**.
  - Search for "how long do I have to ask for a refund" → top hit is the refund chunk (0.668 vs 0.148).
  - Upload through the web BFF.
  - Delete → 204, then 404, **0 chunks in the database and 0 files on the volume**.

## What the live-LLM job proves (real model, no simulation)
Model discovery with capabilities · non-streaming chat with **measured** token counts and $0 local cost · SSE streaming (`start`, ≥ 2 `delta`, `done`) · **fallback** from a model that isn't installed to a working one · embeddings with consistent dimensions. The job is configured to **fail, not skip**, when Ollama is missing (`RAGZ_REQUIRE_OLLAMA=1`).

## What the full-stack smoke test proves (real containers)
- **Health:** the gateway reports the database UP and the ai-engine reachable, and the web BFF lists all components.
- **Auth boundary:** unknown routes and unauthenticated `/api/v1/models` both return 401.
- **Database role:** the ai-engine connects with `rls_enforced: true`.
- **Model API:** an authenticated models call works through gateway → engine.
- **Provider key handling:** creating a provider with a key returns `has_api_key` but no key text, and the **plaintext key is absent from the database**.
- **Internal token:** the ai-engine refuses calls without it.
- **Web path:** the web BFF reaches the gateway using the server-side key.

## Defects found by tests during v0.2 (all fixed)
| Found by | Defect | Severity |
|---|---|---|
| real-Postgres integration tests | Services connected as the Postgres **superuser**, which bypasses RLS even with `FORCE`, so tenant isolation was not enforced for services (also affected the v0.1 Compose stack) | **High** |
| CI (ai-engine) | SSRF guard rejected IPv6 loopback `::1` (Python marks it "reserved") | Medium |
| CI smoke (Docker) | Empty `RAGZ_INTERNAL_API_TOKEN` from Compose treated as a configured token, so every gateway → engine call got 401 | High (availability) |
| CI (gateway) | Extra record constructor broke Spring Boot configuration binding | High (startup) |
| axe (mobile) | Horizontally scrollable table not keyboard-focusable | Medium (a11y) |
| live-LLM job | Test assumed a model id without Ollama's `:latest` tag | Test-only |

## Static checks & scans
| Check | Result |
|---|---|
| ai-engine `ruff check` / `ruff format --check` / `mypy --strict` | pass / pass / pass (20 files) |
| web `eslint --max-warnings=0` / `tsc --noEmit` / `next build` | pass / pass / pass |
| api-gateway `mvn verify` (CI) | pass |
| `docker compose build` + stack start (CI) | pass |
| `npm audit --audit-level=high` | 0 vulnerabilities |
| `pip-audit` (ai-engine runtime deps) | no known vulnerabilities (CI) |
| Java dependency scan | not configured yet (see SECURITY_REPORT) |

_Counting note: database checks are numbered 0–21. Smoke-test "assertions" are the distinct `test`/`jq -e` checks in the CI script (recounted this iteration; v0.2's figure of 13 counted some checks differently)._
