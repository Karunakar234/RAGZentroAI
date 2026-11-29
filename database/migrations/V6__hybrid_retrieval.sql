-- V6: hybrid retrieval (v0.5).
-- 1. Language-aware keyword search: each chunk gets `search_tsv` built with its knowledge base's
--    text-search configuration (headings weighted A, body weighted B). It replaces the V1
--    `content_tsv` column, which used the 'simple' configuration (no stemming) and ignored headings.
-- 2. Per-knowledge-base retrieval defaults: strategy, fusion weights, reranking.
-- 3. Reranking calls are accounted like chat and embeddings.

-- ---------------------------------------------------------------- knowledge bases
ALTER TABLE knowledge_bases
    ADD COLUMN text_search_config text NOT NULL DEFAULT 'english'
        CHECK (text_search_config IN ('simple', 'english', 'spanish', 'french', 'german', 'italian',
                                      'portuguese', 'dutch', 'russian')),
    ADD COLUMN retrieval_strategy text NOT NULL DEFAULT 'hybrid'
        CHECK (retrieval_strategy IN ('vector', 'keyword', 'hybrid', 'hybrid_rerank')),
    ADD COLUMN vector_weight  real NOT NULL DEFAULT 1.0 CHECK (vector_weight BETWEEN 0 AND 10),
    ADD COLUMN keyword_weight real NOT NULL DEFAULT 1.0 CHECK (keyword_weight BETWEEN 0 AND 10),
    ADD COLUMN rerank_model   text CHECK (rerank_model IS NULL OR length(rerank_model) BETWEEN 3 AND 200),
    ADD COLUMN rerank_method  text NOT NULL DEFAULT 'llm' CHECK (rerank_method IN ('llm', 'api')),
    ADD CONSTRAINT knowledge_bases_weights_check CHECK (vector_weight + keyword_weight > 0),
    ADD CONSTRAINT knowledge_bases_rerank_check CHECK (retrieval_strategy <> 'hybrid_rerank' OR rerank_model IS NOT NULL);

-- ---------------------------------------------------------------- chunks: weighted, language-aware tsvector
ALTER TABLE document_chunks ADD COLUMN search_tsv tsvector;

-- Backfill existing chunks. FORCE ROW LEVEL SECURITY also applies to the table owner, so a plain
-- UPDATE here would silently touch zero rows when the migration user is not a superuser. RLS is
-- lifted for the owner only inside this (transactional) migration and restored right after.
ALTER TABLE document_chunks NO FORCE ROW LEVEL SECURITY;
ALTER TABLE knowledge_bases NO FORCE ROW LEVEL SECURITY;
UPDATE document_chunks c
   SET search_tsv = setweight(to_tsvector(kb.text_search_config::regconfig,
                                 coalesce(array_to_string(ARRAY(SELECT jsonb_array_elements_text(c.metadata -> 'headings')), ' '), '')), 'A')
                 || setweight(to_tsvector(kb.text_search_config::regconfig, c.content), 'B')
  FROM knowledge_bases kb WHERE kb.id = c.knowledge_base_id;
ALTER TABLE document_chunks FORCE ROW LEVEL SECURITY;
ALTER TABLE knowledge_bases FORCE ROW LEVEL SECURITY;

DROP INDEX document_chunks_tsv_gin;
ALTER TABLE document_chunks DROP COLUMN content_tsv;
CREATE INDEX document_chunks_search_tsv_gin ON document_chunks USING gin (search_tsv);

-- metadata filters
CREATE INDEX documents_kb_created_idx ON documents (knowledge_base_id, created_at);

-- ---------------------------------------------------------------- usage accounting
ALTER TABLE model_usage DROP CONSTRAINT model_usage_operation_check;
ALTER TABLE model_usage ADD CONSTRAINT model_usage_operation_check
    CHECK (operation IN ('chat', 'embedding', 'rerank'));
