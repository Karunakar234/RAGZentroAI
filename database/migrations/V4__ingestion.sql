-- RAGZentro AI · V4: document ingestion & indexing
--
-- 1. Embeddings of several dimensions (ADR-014): the chunk column becomes an untyped `vector`,
--    each row records its dimension, and one partial HNSW expression index exists per supported
--    dimension. Queries filter on `embedding_dim = N` and cast to `vector(N)` to use the index.
-- 2. Document versions (traceability from every chunk back to the exact uploaded bytes).
-- 3. A durable ingestion job queue with retries, progress and stale-job recovery.

-- ---------------------------------------------------------------- knowledge bases
ALTER TABLE knowledge_bases DROP CONSTRAINT knowledge_bases_embedding_dimensions_check;
ALTER TABLE knowledge_bases
    ALTER COLUMN embedding_model DROP DEFAULT,
    ALTER COLUMN embedding_dimensions DROP DEFAULT,
    ADD CONSTRAINT knowledge_bases_embedding_dimensions_check
        CHECK (embedding_dimensions IN (384, 512, 768, 1024, 1536)),
    ADD COLUMN chunk_size    integer NOT NULL DEFAULT 1000 CHECK (chunk_size BETWEEN 200 AND 8000),
    ADD COLUMN chunk_overlap integer NOT NULL DEFAULT 150,
    ADD COLUMN updated_at    timestamptz NOT NULL DEFAULT now(),
    ADD CONSTRAINT knowledge_bases_chunk_overlap_check CHECK (chunk_overlap >= 0 AND chunk_overlap < chunk_size / 2);

-- ---------------------------------------------------------------- documents
ALTER TABLE documents
    ADD COLUMN size_bytes  bigint CHECK (size_bytes >= 0),
    ADD COLUMN chunk_count integer NOT NULL DEFAULT 0 CHECK (chunk_count >= 0),
    ADD COLUMN indexed_at  timestamptz,
    ADD COLUMN error_code  text;
-- One logical document per name within a knowledge base; re-uploading the name creates a new version.
CREATE UNIQUE INDEX documents_kb_source_uq ON documents (knowledge_base_id, source_uri);

CREATE TABLE document_versions (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    document_id      uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version          integer NOT NULL CHECK (version >= 1),
    content_sha256   char(64) NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes       bigint NOT NULL CHECK (size_bytes >= 0),
    mime_type        text NOT NULL,
    storage_key      text NOT NULL CHECK (storage_key ~ '^[0-9a-f/v-]+$'),  -- generated, never user input
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, version)
);

-- ---------------------------------------------------------------- chunks: multi-dimension embeddings
DROP INDEX document_chunks_embedding_hnsw;
ALTER TABLE document_chunks ALTER COLUMN embedding TYPE vector;
ALTER TABLE document_chunks
    ADD COLUMN knowledge_base_id uuid REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    ADD COLUMN embedding_dim     smallint,
    ADD COLUMN document_version  integer;
UPDATE document_chunks c SET knowledge_base_id = d.knowledge_base_id, document_version = d.version
FROM documents d WHERE d.id = c.document_id;
UPDATE document_chunks SET embedding_dim = vector_dims(embedding) WHERE embedding IS NOT NULL;
ALTER TABLE document_chunks
    ALTER COLUMN knowledge_base_id SET NOT NULL,
    ALTER COLUMN document_version SET NOT NULL,
    ADD CONSTRAINT document_chunks_embedding_dim_check CHECK (
        (embedding IS NULL AND embedding_dim IS NULL)
        OR (embedding_dim IN (384, 512, 768, 1024, 1536) AND vector_dims(embedding) = embedding_dim));
CREATE INDEX document_chunks_kb_idx ON document_chunks (knowledge_base_id);

CREATE INDEX document_chunks_embedding_384  ON document_chunks USING hnsw ((embedding::vector(384))  vector_cosine_ops) WHERE embedding_dim = 384;
CREATE INDEX document_chunks_embedding_512  ON document_chunks USING hnsw ((embedding::vector(512))  vector_cosine_ops) WHERE embedding_dim = 512;
CREATE INDEX document_chunks_embedding_768  ON document_chunks USING hnsw ((embedding::vector(768))  vector_cosine_ops) WHERE embedding_dim = 768;
CREATE INDEX document_chunks_embedding_1024 ON document_chunks USING hnsw ((embedding::vector(1024)) vector_cosine_ops) WHERE embedding_dim = 1024;
CREATE INDEX document_chunks_embedding_1536 ON document_chunks USING hnsw ((embedding::vector(1536)) vector_cosine_ops) WHERE embedding_dim = 1536;

-- ---------------------------------------------------------------- ingestion jobs
CREATE TABLE ingestion_jobs (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    document_id       uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    document_version  integer NOT NULL,
    status            text NOT NULL DEFAULT 'queued'
                      CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    stage             text CHECK (stage IN ('extracting', 'chunking', 'embedding', 'storing')),
    progress          smallint NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    attempts          smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts      smallint NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 10),
    run_after         timestamptz NOT NULL DEFAULT now(),
    locked_by         text,
    heartbeat_at      timestamptz,
    error_code        text,
    error_message     text,  -- safe, user-facing text only (never stack traces or upstream bodies)
    correlation_id    text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    started_at        timestamptz,
    finished_at       timestamptz
);
CREATE INDEX ingestion_jobs_queue_idx ON ingestion_jobs (run_after) WHERE status = 'queued';
CREATE INDEX ingestion_jobs_document_idx ON ingestion_jobs (document_id, created_at DESC);

-- ---------------------------------------------------------------- tenant isolation
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['document_versions', 'ingestion_jobs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid) '
            'WITH CHECK (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid)', t);
    END LOOP;
END $$;

-- ---------------------------------------------------------------- worker functions
-- The ingestion worker serves every tenant, but RLS (correctly) hides other tenants' rows from
-- `ragz_app`. These two SECURITY DEFINER functions are the ONLY cross-tenant operations: they
-- claim or requeue job rows and return (job id, organization id). All further work happens in a
-- normal tenant-scoped transaction. They take no user-controlled SQL and pin search_path.

CREATE FUNCTION claim_ingestion_job(p_worker text)
RETURNS TABLE (job_id uuid, organization_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    UPDATE ingestion_jobs j
       SET status = 'running', locked_by = left(p_worker, 100), attempts = j.attempts + 1,
           started_at = now(), heartbeat_at = now(), stage = 'extracting', progress = 0
     WHERE j.id = (SELECT q.id FROM ingestion_jobs q
                    WHERE q.status = 'queued' AND q.run_after <= now()
                    ORDER BY q.run_after, q.created_at
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1)
    RETURNING j.id, j.organization_id;
$$;

-- Jobs whose worker stopped heart-beating (crash, restart) go back to the queue, or fail once
-- their attempts are used up.
CREATE FUNCTION requeue_stale_ingestion_jobs(p_stale_after interval)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE n integer;
BEGIN
    WITH stale AS (
        SELECT id, attempts, max_attempts FROM ingestion_jobs
         WHERE status = 'running' AND heartbeat_at < now() - p_stale_after
         FOR UPDATE SKIP LOCKED
    ), upd AS (
        UPDATE ingestion_jobs j
           SET status = CASE WHEN s.attempts >= s.max_attempts THEN 'failed' ELSE 'queued' END,
               error_code = CASE WHEN s.attempts >= s.max_attempts THEN 'worker_lost' ELSE j.error_code END,
               error_message = CASE WHEN s.attempts >= s.max_attempts
                                    THEN 'Processing stopped unexpectedly too many times.' ELSE j.error_message END,
               finished_at = CASE WHEN s.attempts >= s.max_attempts THEN now() ELSE NULL END,
               locked_by = NULL, run_after = now()
          FROM stale s WHERE j.id = s.id
        RETURNING j.id, j.document_id, j.status
    ), docs AS (
        UPDATE documents d SET status = 'failed', error_code = 'worker_lost', updated_at = now()
          FROM upd WHERE upd.status = 'failed' AND d.id = upd.document_id
        RETURNING d.id
    )
    SELECT count(*) INTO n FROM upd;
    RETURN n;
END $$;

REVOKE ALL ON FUNCTION claim_ingestion_job(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION requeue_stale_ingestion_jobs(interval) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION claim_ingestion_job(text) TO ragz_app;
GRANT EXECUTE ON FUNCTION requeue_stale_ingestion_jobs(interval) TO ragz_app;
