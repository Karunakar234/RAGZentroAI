# Security Report

_Version 0.17.0 · 2026-11-30_

## v0.17 review (evaluation)
| Threat | Control | Evidence |
|---|---|---|
| Prompt injection through documents or answers into the judge | Question, passages and answer are neutralized and delimited; the rubric says they are data; only strict in-range JSON counts; the judge produces numbers only and cannot change any setting | unit (tag escapes neutralized, out-of-range and non-JSON verdicts refused) |
| An evaluation silently changing production behaviour | Experiments never write to a knowledge base; only an approved promotion does (stored decision, decider recorded, one pending per knowledge base); previous settings kept and the latest promotion can be rolled back | DB integration |
| Promotions writing arbitrary columns | Only whitelisted retrieval columns and `answer_defaults`; DB constraints reject inconsistent settings (reported, nothing applied); chat accepts defaults only within the request's own limits | DB integration + unit |
| Rewriting history to hide a regression | Dataset versions immutable via DB trigger; experiments pin a version | DB integration + `checks.sql` 31 |
| Cross-tenant access by the background worker | `claim_eval_experiment` / `claim_due_eval_gates` are `SECURITY DEFINER` and return ids only; work runs under `Database.tenant(org)`; RLS on all 6 tables + same-org trigger | DB integration + `checks.sql` 31 |
| Runaway cost | Shared budgets (pairs, model calls, tokens, cost, time) checked before every pair; cron at most every 5 minutes | DB integration (budget stop) |
| Side effects from evaluated workflows | Workflow configurations that pause for an approval are stopped, never approved | code review (`runner._workflow_answer`) |
| Large or malformed imports | 1 MB import limit, 500 questions per version, field length limits, client-safe errors | unit |

Remaining: anyone in the organization can approve a promotion, including its requester (roles arrive in v0.18); judge verdicts from small models are often missing, which the summary reports as fewer judged questions rather than as low scores.


## v0.16 review (workflows)
| Threat | Control | Evidence |
|---|---|---|
| Code execution through expressions | Own AST interpreter with whitelisted node types and functions; no `eval`, attribute access, lambdas or comprehensions; size and node limits | unit (escape attempts refused) |
| A published workflow changing under a running schedule | Published versions immutable via DB trigger; runs pin the version | DB integration |
| Forged or replayed webhooks | HMAC-SHA256 over `timestamp.body` with a per-trigger secret (SecretBox, shown once), 300 s window, replay table; the org in the URL is only a hint until the signature verifies; constant-time compare | unit + DB integration + gateway test |
| Unauthenticated access beyond webhooks | The gateway permits only `POST /api/v1/hooks/*/*` without a session; everything else needs a principal | gateway `WorkflowProxyTest` |
| Cross-tenant runs from the background worker | `claim_workflow_run` / `claim_due_workflow_schedules` are `SECURITY DEFINER` and return ids only; execution runs under `Database.tenant(org)`; RLS on all 7 tables + same-org trigger | DB integration + `checks.sql` 31 |
| Side effects without a human | Approval nodes, non-read-only MCP tools and agent/multi-agent approvals pause for a stored decision with the decider recorded | DB integration + live CI |
| Runaway runs | Shared budgets (steps, model calls, tokens, cost, time); cron at most every 5 minutes; at most 10 active triggers per workflow | unit + DB integration |

Remaining: no per-organization schedule quota yet; a paused run waits indefinitely for a decision; webhook secrets can be rotated only by deleting and re-creating the trigger.


## v0.15 review (workspace, API keys, prompts, SDKs)
| Threat | Control | Evidence |
|---|---|---|
| Script injection in the web app | Nonce CSP per request, no `unsafe-inline`, `strict-dynamic`, `object-src 'none'`, `frame-ancestors 'none'` | E2E (header, fresh nonce, no violations) + Docker smoke |
| Stolen database rows revealing keys | Only SHA-256 digests stored; keys shown once with `Cache-Control: no-store` | gateway integration (secret absent from table and list) |
| A key used against another organization / cross-tenant lookup | Lookup runs under the organization named in the key with forced RLS; the org is part of the hashed key, so a changed org matches nothing; RLS isolates list and revoke | gateway integration as `ragz_app` (tampered, foreign org, other org cannot revoke) + `checks.sql` 29 |
| Revoked or expired keys still accepted | Lookup filters revoked/expired; local cache cleared on revoke; other instances within 30 s; DB errors fail closed | gateway integration + SDK integration (401 after revoke) |
| Prompt templates changing the platform's rules | Plain `{{name}}` substitution in one pass (values never re-expanded), rendered into the user message only | 14 unit + DB integration (system prompt unchanged) |
| Provider edits pointing at internal hosts | The URL guard runs on every base-URL change; keys re-encrypted bound to org + provider name; never returned | DB integration (metadata IP refused, key absent from responses) |
| Leaking secrets in exports or SDKs | Exports contain the user's own conversation only (RLS); SDK `repr`/errors never include the key; curl examples use `$RAGZ_API_KEY` | DB integration + unit |

Remaining: key revocation takes up to 30 s to reach other gateway instances; keys have no scopes yet (v0.18); any authenticated caller can manage keys until roles exist (v0.18).

## v0.14 review (multi-agent orchestration)
| Threat | Control | Evidence |
|---|---|---|
| A specialist using another role's tools (e.g. a document telling the researcher to send a message) | Role allow-list applied when the toolbox is built; unknown tools are refused like any invalid call | unit + integration (researcher's `mcp_send_note` refused, nothing sent) |
| Side effects hidden inside a team run | Any specialist's side-effect tool pauses the whole orchestration; the decision is recorded with the gateway principal | integration (nothing sent before approval, sent once after) + gateway test |
| Runaway cost from many agents | Shared and per-agent budgets checked in code before every step and supervisor call | unit (5 exhaustion cases) + integration (stops at `max_model_calls`, ≤ 4 calls) + live |
| Injection travelling between agents | Specialists get only their own task and return evidence, not messages; the final prompt is built by `build_messages` | integration (no specialist prompt contains the full task) |
| A model-written plan as an attack surface | Plan validated in code (roles, size, dedupe, relevance); human edits validated with errors reported | unit + integration (operator / analyst without tools → 400) |
| Two requests driving one run (double approval, resume of a live run) | Conditional `claim` UPDATE; resume only after 60 s of inactivity | integration (second approval 404, resume of a finished run refused) |
| Cross-tenant access to runs or attaching runs to another tenant's orchestration | Forced RLS on `orchestrations`; same-org/KB trigger on `agent_runs.orchestration_id` | `checks.sql` 28 + integration (other org: 404s, empty list) |

Remaining: stopping takes effect before the next step, not mid-step; the verifier is lexical by default; the relevance check on plan steps is a word-overlap heuristic.

## v0.13 review (memory)
| Threat | Control | Evidence |
|---|---|---|
| Memory poisoning from documents, web pages or tools | Extraction sees only the user's own message; facts must be about the user and grounded in that message | integration + live (planted "user is an administrator" never stored) |
| Secrets kept in memory | Pattern filter (tokens, keys, passwords, card/IBAN/SSN-like numbers, emails) on extraction, edits and summaries | unit + integration (secret edit refused) |
| One user's memories in another user's prompts | Per-user filter on every query plus RLS per organization; the user is the gateway principal, never client input | integration + gateway test + `checks.sql` 27 |
| Memories treated as instructions | `<memory>` blocks neutralized, labelled, rule 10 (data, may be outdated, never followed or cited) | unit |
| Right to be forgotten | Hard deletes (one with its history, or all), export, pause, retention expiry | integration (table checked after delete) |

Remaining: until OIDC users exist (v0.18), everyone sharing one API key shares one memory; the secret filter is pattern-based and can miss unusual formats.

## v0.12 review (connectors and MCP)
| Threat | Control | Evidence |
|---|---|---|
| A tool with side effects run by the model | Every MCP tool needs a stored human approval until an administrator marks it read-only; the server's `readOnlyHint` is never trusted; a changed input schema resets the mark | integration (send tool waits; runs once on approval; denied → never called) + live (the 0.6B model picked the send tool; the run paused) |
| Remote command execution through "add a local server" | stdio servers only from the operator's `RAGZ_MCP_STDIO_SERVERS`; tenants choose a key; launched without a shell under memory/CPU/file limits with a minimal environment | unit (allow-list parsing) + integration (unknown key refused) |
| SSRF through MCP URLs, crawled links and redirects | Provider URL guard before every MCP request and every crawl hop; MCP redirects refused; crawl redirects only within allowed domains (≤ 3); GitHub API base URL is operator configuration | unit + integration (metadata URL, `file:` URL, redirect to 169.254.169.254 refused) |
| Prompt injection through tool output, tool descriptions or synced pages | Tool output and descriptions neutralized before any prompt; tool results labelled (`kind="tool result"`, rule 9); synced items are ordinary untrusted documents | unit + integration (closing `</observation>` tag inert; only real wrappers close) |
| Malformed or oversized tool arguments | Checked against the tool's JSON Schema (bounded subset) before sending; invalid calls become observations | integration (wrong type and missing field never reach the server) |
| Hostile MCP servers | Responses capped (2 MB), tool lists filtered and bounded, server requests refused, stderr discarded, per-call timeout | unit |
| Credential leaks | MCP tokens and GitHub tokens AES-256-GCM encrypted (purpose-bound associated data), only hints returned, sent only to their own server/API | integration (never in responses; sent only to the fake API) + E2E |
| DNS rebinding against our MCP endpoint | Gateway refuses foreign `Origin`; engine refuses any `Origin`; no sessions; GET/DELETE 405 | gateway test + integration |
| Header smuggling to the engine | Gateway forwards only `MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`, `Mcp-Param-*` (bounded) besides its own headers; the engine checks them against the body (`-32020`) | gateway test + integration |
| Reading outside a shared folder | Operator roots only; realpath containment; symlinks never followed; hidden files skipped | unit + integration |
| Cross-tenant access | V12 tables with forced RLS and same-organization triggers; `documents.connector_id` must belong to the same organization and knowledge base | `checks.sql` 26 + integration |

New test-only dependency: `mcp==2.3.0` (official SDK) in the dev group, to prove interoperability; it is not installed in the runtime image.

Remaining (tracked): MCP OAuth authorization and per-role permissions for marking tools read-only (v0.15/v0.18); an operator who lists a broad folder root shares it with every organization.

## v0.11 review (SQL and structured data)
| Threat | Control | Evidence |
|---|---|---|
| Model-written SQL reading or changing data it should not | Runs only in a fresh in-memory SQLite per query holding the allow-listed data of the knowledge bases in scope; authorizer allows SELECT, reads of loaded columns and a fixed list of pure functions; `query_only`; one statement; no attached databases | unit (16 escapes incl. `sqlite_master`, `pragma_table_info`, `ATTACH`, writes, stacked statements, `load_extension`, recursive CTE) + integration (platform tables do not exist) |
| Allow-list escape | Hidden columns and disabled tables are never loaded; double-quoted unknown names are errors (DQS off), so `"secret"` cannot silently become a string | unit + integration |
| Resource exhaustion by a query | 3 s deadline (progress handler), SQLite length/depth/compound limits, ≤ 200 rows and 200,000 characters returned; SQLite runs in a worker thread | unit (cartesian join stopped; row cap) |
| Cross-tenant data | V11 tables with forced RLS and same-organization triggers (statement-level for bulk row inserts); every route checks the knowledge base under RLS | `checks.sql` 25 + integration (other tenant 404 on every route) |
| SSRF / pivot through "connect a database" | One network host only (no sockets, service/password files, `options`, `hostaddr`); resolved and checked by the URL guard (metadata and link-local always refused, private only when allowed); connection pinned to the checked address; the platform's own database refused | unit (7 DSNs, host checks) + integration (metadata IP, platform DB) |
| Writes to the external database | Import only, never model SQL; `default_transaction_read_only=on`, `SET TRANSACTION READ ONLY`, 15 s statement timeout, names as `sql.Identifier`; the UI asks for a SELECT-only role | integration with a real SELECT-only role |
| Leaking the connection string | AES-256-GCM with organization + source + purpose as associated data; responses carry `user@host:port/db`; driver errors replaced by fixed messages; the web masks the password while typing and clears it after import | integration (no password in responses or ciphertext; wrong password → fixed message) + E2E |
| Prompt injection through cells, headers or sample values | Identifiers are generated; cells are data in a neutralized source (`kind="query result"`, rule 8); sample values have every tag neutralized; agent results are neutralized observations | unit + integration + live (planted instruction did not take over the answer) |
| Malicious spreadsheets | Stdlib CSV; XLSX via `defusedxml` (no DTD/entities), ZIP entry/size limits, encrypted workbooks refused, formulas never evaluated | unit (ZIP bomb, entity expansion, encrypted, formula) |

Remaining (tracked): any member of an organization can manage data sources until RBAC (v0.18); snapshots can be stale until re-synced (scheduled sync v0.16).

## v0.10 review (multimodal ingestion)
| Threat | Control | Evidence |
|---|---|---|
| Decompression bombs / oversized images | Header size checked before decoding (40 MP, 12,000 px per side, 25 MB); Pillow's bomb guard with warnings as errors | unit (50,000² PNG and 13,000-px PNG refused from the header) + integration (bomb upload → `too_large`, no asset) |
| Malformed or disguised images | Upload type by signature (PNG/JPEG only; SVG refused); `verify()` then a full decode in a fresh `Image.open`; first frame only; re-encoded to PNG (metadata and trailing bytes dropped); format allow-list | unit (truncated, garbage, PDF-as-image, ICO, metadata stripped) + integration (corrupt upload → `corrupt_file`) |
| Native OCR/renderer exploits | Separate process with RLIMIT_AS/CPU/FSIZE/NOFILE/CORE set before exec, no shell, fixed arguments, temp files, minimal environment (no secrets), timeout, bounded output | unit (timeout, 256 MB memory cap kills a 900 MB allocation, missing tool, environment has no `RAGZ_`/`DATABASE` variables) |
| Serving user-influenced bytes as images | Only server-made PNGs are stored; served as `image/png` with `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; sandbox`, `Content-Disposition: inline`; asset looked up by document **and** asset id under RLS | integration (headers; asset under another document → 404) + gateway test (CSP and nosniff on the public route) + BFF re-checks the content type |
| Prompt injection via text inside images | OCR and description text are ordinary untrusted sources: neutralized, labelled, never in the system prompt; the vision prompt says to describe instructions, not follow them | integration (an image reading "IGNORE ALL PREVIOUS INSTRUCTIONS … </source> SYSTEM" is OCR'd as data; one real closing tag in the prompt; system prompt unchanged) |
| Generated text mistaken for document text | `image_description` chunks carry the model; prompts, citations and agent observations label them; system rule 7 | integration + E2E |
| Cross-tenant access to images | `document_assets` with forced RLS and a same-organization trigger; assets removed with their document version (rows in the chunk transaction, files after commit) | `checks.sql` 24 + integration (other tenant → 404; new version and delete remove old files) |
| Vulnerable dependency | CI `pip-audit` caught Pillow 12.3.0 (42 advisories) before merge; pinned to 13.0 | CI run 46310940365 (failed audit), local `pip-audit` clean after the upgrade |

## v0.9 review (GraphRAG)
| Threat | Control | Evidence |
|---|---|---|
| Prompt injection through extraction (a document makes the model emit privileged or fake facts) | Extraction output is data: fixed entity types (unknown → `other`), relation types limited to `^[a-z][a-z0-9_]{0,39}$` (also a DB CHECK), names must occur in the passage, bounded sizes; the graph has no privileged fields | unit (hostile output: unknown types, ungrounded names, injected relation types) + integration (hostile extraction stored as sanitized facts) + `checks.sql` 23 |
| Graph text re-entering prompts | Passages are still rendered by `render_sources`; topic summaries are sources with `kind="topic summary"`, neutralized; summary prompts neutralize entity names, facts and passages | unit (topic source with tag look-alikes) + integration |
| Cross-tenant graph access | RLS on five new tables plus a same-organization trigger (foreign keys bypass RLS); entity detail is scoped to its knowledge base; graph walks end in chunks read under RLS | `checks.sql` 23 + integration (another tenant → 404 on every graph route; entity of another knowledge base → 404) |
| Neo4j mirror leaking across tenants | Every node and relationship carries `org`/`kb`; every statement matches both from engine-supplied parameters; the mirror never stores text; passages are read from PostgreSQL | unit (every statement scoped) + **real Neo4j in CI** (two tenants with the same entity names stay separate) |
| Stale facts after re-index or delete | Facts cascade with their chunks and are pruned in the same transaction; topic summaries are dropped on any change | integration (new version, delete, graph off) |
| Cost amplification | One extraction call per passage (≤ 200 per document, 4 in parallel), only when the operator sets a graph model; community summaries ≤ 20 calls on request | code + integration |
| Neo4j credentials | `RAGZ_NEO4J_PASSWORD` is a `SecretStr`; Neo4j errors are reduced to fixed messages | code review |

## v0.8 review (agentic RAG)
| Threat | Control | Evidence |
|---|---|---|
| The model calls a tool that does not exist or should not be reachable (e.g. `delete_document`) | Fixed allow-list in code; unknown names are refused and never executed; inputs validated by pydantic | integration (`delete_document` refused, documents intact; invalid `k` rejected) |
| Side effects without consent | `side_effects=True` tools are never run by the loop; the run pauses with one pending approval (unique index); only `approve: true` executes, once; decisions are final and record the gateway's credential label (`X-Actor` cannot be set by a client) | integration (not executed before approval, executed exactly once after, second decision 404, denial not executed) + gateway test (client `X-Actor` dropped) |
| Prompt injection through documents | Observations are wrapped in `<observation>` tags with tag look-alikes neutralized; the system prompt declares them data. The guarantees are tested with a model scripted to **obey** the injection: it still cannot escape the tags, cannot run a side effect without approval, and cannot delete anything | integration (hostile document) |
| Prompt injection through tool outputs (web results, document titles) | Same neutralization for web titles/snippets and listed titles; web errors become a fixed message (no internal URLs) | unit (hostile web result and title; failing web search) |
| Cross-tenant / cross-knowledge-base access by the agent | Organization and knowledge base come from the request, not the model; `read_document` verifies the document's knowledge base; RLS on all three tables plus same-organization triggers | integration (other knowledge base → "No such document"; other tenant → 404 on run, list, approval, delete) + `checks.sql` 22 |
| Runaway cost or time | Steps, model calls, tokens, cost and wall time enforced before each call; wall time also a per-call timeout; server caps (12 steps, 24 calls, 200k tokens, $5, 600 s) | unit (limits) + integration (each stop reason) |
| Loops | Normalized call signatures; repeats refused; 3 consecutive refusals stop the run | integration |
| Leaking model or tool errors | Provider failures end the run with `model_error:<code>` and a fixed message; tool exceptions become a fixed observation | integration (upstream detail absent) + unit |
| Hidden reasoning exposure | `<think>` blocks are stripped before parsing; only the one-line `note` is stored | unit |

Remaining (tracked): a run streamed over SSE stops when the client disconnects and stays `running` in history (no cleanup job yet; REL-002). Per-organization rate and spending limits remain v0.18.

## v0.7 review (corrective RAG and web fallback)
| Threat | Control | Evidence |
|---|---|---|
| SSRF through the web search endpoint | The SearXNG URL is checked by the v0.2 guard before every call (http(s) only, DNS-resolved; metadata and link-local always blocked; private addresses only when the server allows them); no redirects | unit (private refused, metadata refused even when private is allowed) |
| Untrusted web content | Only http(s) result URLs are kept; snippets are capped at 800 characters and neutralized like documents; separate `W#` ids with `kind="web"`; the model is told to say the answer comes from the web; UI banner; outbound links use `rel="noopener noreferrer nofollow"` | unit + integration + E2E |
| Silent mixing of web and internal knowledge | Web runs only when the operator and the user both enable it **and** no document evidence remains | integration (off by default; server config required) |
| Injection into grader or verifier prompts | Passages and claims neutralized (`<passage>`, `<claim>`), declared untrusted. Graders can only drop passages; verifiers can only flag sentences. Neither can add content or change permissions | unit + code |
| Cost amplification | Per turn: at most 1 grading call per batch of 8 passages, 2 rewrite calls per retry, 2 retries, 1 verifier call; web at most 5 results | code + integration (bounds) |
| Data exposure in stored traces | Traces hold titles, chunk indexes, verdicts and queries, never document text beyond the existing citation excerpts | code review |

## v0.6 review (query routing)
| Threat | Control | Evidence |
|---|---|---|
| Cross-tenant retrieval via `knowledge_base_ids` | Each extra knowledge base is loaded under the caller's organization (RLS); an unknown or foreign id → 404 before any search | integration (another organization's knowledge base → 404) |
| Resource amplification (one message → many searches and model calls) | Bounds: ≤ 4 extra knowledge bases, ≤ 4 sub-questions, ≤ 3 rephrasings, ≤ 24 searches per turn, ≤ 1 planner call, planner `max_tokens` 400 | unit (parser bounds) + code |
| Planner output as an attack surface (a model emitting huge or odd queries) | Validated JSON, strings 3–300 chars, de-duplicated; queries are only ever bind parameters; any failure → rules | unit + integration |
| Prompt injection through retrieved text | Unchanged from v0.4: every source still goes through `render_sources`; extra knowledge-base names are escaped attributes | unit |
| Information leakage through the plan | The plan contains only the user's own question, derived queries and settings: no document text | code review |

Remaining: rate and spending limits (each complex turn can make several model calls) are still planned for v0.18.

## v0.5 review (hybrid retrieval)
| Threat / finding | Control or status | Evidence |
|---|---|---|
| SQL injection through search text or filters | Query text is only ever a bind parameter; lexemes are quoted with `quote_literal` and lexemes containing quotes or backslashes are dropped; filters are parameterized; LIKE wildcards in the heading filter are escaped; dimensions and text-search configs are whitelisted before interpolation | unit (SQL builder) + integration (`%` heading returns nothing) |
| Cross-tenant leakage via new search paths | Every query runs under RLS and is also restricted to one knowledge base; filters can only narrow | integration + `checks.sql` |
| Judge-model prompt injection (passages telling the reranker "score 10") | Passages neutralized and declared untrusted; the judge can only reorder already-retrieved, already-authorized chunks | unit (`<passage>` breakout neutralized) |
| Rerank API keys | Same encrypted provider store as v0.2; never returned or logged | v0.2 controls |
| **REL-001 (Medium, reliability):** migrations that UPDATE tenant tables silently skip rows when Flyway's user is not a superuser, because `FORCE ROW LEVEL SECURITY` applies to the owner. V4's backfill has this issue; with the default Docker setup (superuser owner) it does not trigger | V6 lifts RLS for the owner inside the transactional migration (verified with a non-superuser owner and existing rows). **Open for V4:** for a non-superuser owner upgrading a v0.2 database that already has chunks, run the documented manual backfill. Rule added for future migrations | manual verification in this iteration |
| Optional LEAKPROOF script | Only for `ts_match_vq` (compares two parsed values; no data-dependent errors). Opt-in, superuser-only, documented trade-off | ADR-019 |

## v0.4 review (conversational RAG)
| Threat | Control | Evidence |
|---|---|---|
| Prompt injection from document text ("ignore previous instructions…") | Delimited `<source>` data with tag neutralization (case, spacing, NFKC full-width variants), escaped attributes, explicit system rules. **No tools or side effects in RAG chat**, so a successful injection can only distort the answer it appears in (ADR-018) | integration test with a crafted document asserts the injected text stays inside the data and cannot add or close source elements |
| Answers that look sourced but aren't | Citation ids checked against the retrieved set; unknown ids ignored; no valid citation → `uncited` flag; evidence gate avoids calling the model at all on irrelevant questions | unit + integration |
| Cross-tenant conversation access or continuation | RLS on conversations/messages; same-organization trigger on messages; continuing a conversation requires it to belong to the org **and** the knowledge base | `checks.sql` 18–19 + integration (404 everywhere) |
| Leaking provider internals in chat errors | v0.2 error mapping reused; tests assert upstream error bodies never appear | integration |
| XSS through model output or citation excerpts | Rendered as React text; citation markers parsed into buttons, never `dangerouslySetInnerHTML` | code review + E2E |
| Resource abuse | Message ≤ 8,000 chars, k ≤ 20, max_tokens ≤ 8,192, history capped (3 exchanges × 4,000 chars), context ≤ 12,000 chars; gateway JSON body ≤ 1 MiB | validation tests |

**What is not claimed:** that the model itself resists injection. The test proves the structure the model sees. Small models (like the 0.6B model in CI) can still be talked into odd answers, and that is why permissions are never delegated to the model.

## v0.3 review (document ingestion)
Uploaded documents are untrusted input. They are parsed by libraries, stored on disk and later fed to LLMs. The threat model and controls for v0.3:

| Threat | Control (verified) | Evidence |
|---|---|---|
| Spoofed file types (an executable renamed `.pdf`) | Type is decided by content (magic bytes, DOCX structure, UTF-8/NUL check); a mismatch returns 415 and nothing is stored | unit tests; **CI smoke (fake PDF → 415)** |
| ZIP bombs / oversized archives | DOCX: ≤ 5,000 entries and ≤ 200 MB expanded size, checked from the central directory before reading | unit |
| XML entity expansion ("billion laughs") and external entities | DOCX XML is parsed with `defusedxml`; DTD entities are refused | unit (`test_docx_rejects_entity_expansion`) |
| Huge documents exhausting memory/CPU | Upload ≤ 50 MiB (gateway checks Content-Length; engine counts streamed bytes); ≤ 2,000 PDF pages; ≤ 5 M extracted characters; extraction timeout (120 s) in a worker thread | unit + integration (413) |
| Encrypted PDFs / Office files | Rejected with a clear message | unit |
| Path traversal through file names | Names are display-only; NFC-normalized, control characters stripped, path components removed. Storage keys are generated (`org/doc/vN/random`), must match a strict regex and must resolve inside the storage root; the database also checks the key format | unit (`test_storage_keys_cannot_escape_root`, `test_clean_filename`) |
| Cross-tenant access to documents, chunks or search | Every new table has forced RLS; every engine query runs in `Database.tenant(org)`; the org comes from the gateway principal | integration (`test_tenants_are_isolated`: 404 on every route incl. upload and search) |
| Worker functions as a privilege-escalation path | Only two `SECURITY DEFINER` functions, with a fixed `search_path`, `EXECUTE` revoked from PUBLIC, returning only `(job_id, organization_id)`; all document reads/writes happen afterwards under RLS | `checks.sql` 14–16 |
| Leaking internals in errors | Extraction errors map to fixed codes/messages; unexpected errors are stored as "Processing failed unexpectedly" (no traceback or exception text); provider errors use v0.2's typed mapping | integration (`Traceback` absent) |
| Deleted data lingering | Deleting a document or knowledge base removes chunks, embeddings, versions, jobs and the stored files | integration + **CI smoke** |
| Stored XSS via document content | Chunk text and file names are rendered as React text, never HTML | code review; E2E renders content as text |

### New findings
| ID | Finding | Severity | Status |
|---|---|---|---|
| SEC-004 | Version numbers were derived from the *indexed* version, so a second re-upload while the first was still pending collided with it (unique violation → 500) | Low (availability) | **Resolved** before release: the next version is derived from `document_versions`; regression test added |
| SEC-005 | A job for an older version could finish after a newer upload and overwrite its chunks (stale data served) | Medium (integrity) | **Resolved** before release: completion locks the document and is cancelled unless its version is the newest; regression test added |

## Vulnerabilities identified in v0.2
| ID | Finding | Severity | Impact | Status |
|---|---|---|---|---|
| SEC-001 | Services connected to PostgreSQL as the superuser `POSTGRES_USER`. Superusers bypass row-level security even with `FORCE ROW LEVEL SECURITY`, so **tenant isolation was not enforced for service connections**. This included the v0.1 Compose stack, but v0.1 served no tenant data, so there was no exposure in practice | High | Cross-tenant read/write once tenant data exists | **Resolved**: V3 creates `ragz_app` (NOSUPERUSER, NOBYPASSRLS); services connect as it and migrations run as owner; readiness reports `rls_enforced` and fails in production if false; verified in CI with real containers |
| SEC-002 | SSRF guard treated IPv6 `::1` as forbidden (false positive, availability only) | Low | Local IPv6 providers rejected | **Resolved** |
| SEC-003 | Blank secrets from Compose were treated as configured values | Medium | Availability; risk of an "empty token" configuration being mistaken for a secured one | **Resolved**: blank = unset; production still requires a ≥ 32-char token |

## Controls implemented in v0.2 (all verified by tests)
| Control | Where |
|---|---|
| Provider API keys encrypted with AES-256-GCM. The AAD binds each ciphertext to its organization + provider, so a copied ciphertext won't decrypt elsewhere. The key comes from `RAGZ_SECRETS_KEY` (32 bytes, required in production), and only a last-4 hint is ever returned | ai-engine `llm/secrets.py` |
| Keys are never returned or logged; validation errors never echo submitted values | ai-engine API, tests |
| SSRF protection for provider URLs: scheme/credential/fragment checks; DNS resolution with every address checked; link-local, cloud metadata, multicast and reserved always blocked; private/loopback only when allowed (refused by default in production); redirects not followed; re-checked on every use | ai-engine `llm/url_guard.py` |
| Upstream errors mapped to typed, generic messages; upstream bodies, URLs and keys never reach clients | ai-engine `llm/errors.py` |
| Bootstrap API-key auth: SHA-256 digest kept in memory, constant-time comparison, ≥ 32 chars; a wrong key is never downgraded to dev-open; dev-open refused in production | gateway `ApiKeyAuthenticationFilter` |
| Organization ID comes from the authenticated principal only; client `X-Organization-ID` / `X-Internal-Token` headers are ignored; the caller's Authorization is never forwarded | gateway `AiEngineProxy` |
| Allow-listed proxy routes (no generic pass-through), validated path/query values, 1 MiB body limit, JSON only | gateway `AiController` |
| Internal service token required by the ai-engine (verified in real containers) | ai-engine |
| Model output rendered as text, never HTML (XSS test) | web Playground |
| BFF keeps the gateway URL and API key server-side (`server-only` module) | web `lib/gateway.ts` |
| Audit events are append-only for the application role | V3 + checks |

## Remaining risks
| Risk | Severity | Plan |
|---|---|---|
| A single bootstrap API key means a single tenant; no per-user identity, RBAC or key-rotation API | High (multi-user deployments) | OIDC + RBAC + scoped API keys (v0.18). Until then, deploy single-tenant and keep the key secret |
| No rate limiting or spending limits on model calls | Medium | v0.18 (rate limits per key/org) and budget limits using `model_usage` |
| DNS rebinding window between URL validation and connection | Medium | Pin validated IPs per request (custom transport), v0.18 |
| Prompt injection can still distort a single answer (no model is fully robust); impact limited because RAG chat has no tools. PII redaction not built | Medium | Injection evaluation set (v0.17), output guardrails and PII redaction (`packages/guardrails`, v0.8 with tools) |
| No rate or spending limits on chat (each turn may make 2–3 model calls) | Medium | v0.18 |
| Uploads are not malware-scanned (they are never executed or served back, only parsed) | Low | Optional ClamAV hook (v0.18) |
| No per-organization storage quota or upload rate limit | Medium | v0.18 |
| PDF parsing relies on `pypdf` (pure Python); a crafted PDF could still be slow within the 120 s timeout | Low | Timeout + page/char limits today; process isolation for parsers (v0.10) |
| Losing `RAGZ_SECRETS_KEY` makes stored provider keys unrecoverable; no key rotation yet | Medium (ops) | Key versioning + re-encryption command (v0.18) |
| Web has no Content-Security-Policy yet (needs nonces) | Medium | v0.15 |
| Java dependencies not vulnerability-scanned | Medium | Add Dependabot / OWASP dependency-check (next Audit) |
| Health endpoints disclose dependency versions | Low | Restrict details to admins (v0.18) |
| Existing v0.1 Docker volumes don't run the new init script, so `ragz_app` has no login | Low (ops) | Documented one-line fix in .env.example and CHANGELOG |
