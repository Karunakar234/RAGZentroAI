# Roadmap

A release is marked done only when its acceptance criteria are verified (see IMPLEMENTATION_STATUS.md).

| Release | Theme | Key acceptance criteria | Status |
|---|---|---|---|
| **v0.1** | Project foundation | Monorepo; web + gateway + ai-engine + Postgres/pgvector; health endpoints; Docker Compose; CI; tests | **✅ Complete (verified 2026-11-28)** |
| **v0.2** | Universal AI model gateway | Provider interface; Ollama + OpenAI-compatible adapters; streaming (SSE); capability detection; token/cost tracking; fallback; secrets encrypted at rest | **✅ Complete (verified 2026-11-28)** |
| **v0.3** | Document ingestion & indexing | Upload API; PDF/DOCX/MD/HTML/TXT extraction; hashing + dedupe; configurable chunking; batched embeddings; async jobs with progress and retry; deletion cleans up embeddings | **✅ Complete (verified 2026-11-28)** |
| **v0.4** | Basic & conversational RAG | Chat API + UI with citations; query condensation for follow-ups; "insufficient evidence" responses | **✅ Complete (verified 2026-11-28)** |
| **v0.5** | Hybrid retrieval & reranking | BM25/tsvector + vector with reciprocal rank fusion; cross-encoder reranker; metadata filters | **✅ Complete (verified 2026-11-28)** |
| **v0.6** | Intelligent query routing | Intent classification, rewriting, decomposition, multi-query; strategy auto-selection | **✅ Complete (verified 2026-11-28)** |
| **v0.7** | Corrective & adaptive RAG | Relevance grading, bounded retries, web fallback, sufficiency checks | **✅ Complete (verified 2026-11-29)** |
| **v0.8** | Agentic RAG | Tool-using retrieval agent with budgets, execution history, loop prevention | **✅ Complete (verified 2026-11-29)** |
| **v0.9** | GraphRAG | Entity/relation extraction, Neo4j adapter, graph + vector retrieval | **✅ Complete (verified 2026-11-29)** |
| **v0.10** | Multimodal RAG | Images/tables/OCR, vision models | **✅ Complete (verified 2026-11-29)** |
| **v0.11** | SQL & structured data agents | Read-only SQL agent with allow-listed schemas | **✅ Complete (verified 2026-11-29)** |
| **v0.12** | Connectors & MCP | MCP client/server, web/GitHub/Drive connectors | **✅ Complete (verified 2026-11-29)** |
| **v0.13** | AI memory engine | Short/long-term, episodic, semantic memory with user controls | **✅ Complete (verified 2026-11-30)** |
| **v0.14** | Multi-agent orchestration | Supervisor/planner/verifier agents, human approvals, checkpoints | **✅ Complete (verified 2026-11-30)** |
| **v0.15** | Complete frontend workspace | All modules navigable, command palette, developer portal, SDKs | **✅ Complete (verified 2026-11-30)** |
| **v0.16** | Visual workflow builder | React Flow editor with typed nodes, versioning, test runs | **✅ Complete (verified 2026-11-30)** |
| **v0.17** | Evaluation & optimization studio | Datasets, Recall@K/MRR/NDCG/faithfulness, A/B configs, approval-gated rollout | **✅ Complete (verified 2026-11-30)** |
| v0.18 | Enterprise security hardening | OIDC/JWT, RBAC, per-request RLS context, audit, PII redaction, rate limits | **Next** |
| v0.19 | Performance & reliability | OpenTelemetry, Prometheus/Grafana, caching, circuit breakers, load tests | Planned |
| v1.0 | Production-ready | All gates green; documented backup/restore; security review | Planned |

The 25 RAG strategies in the product spec map onto v0.4–v0.13. Each is a separate module with its own tests and benchmark, not a wrapper around one retrieval function.
