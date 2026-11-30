-- Behavioural checks for the schema. Every block raises an exception on failure.
-- Data checks run AS the real application role `ragz_app` (created by V3), so RLS and grants are
-- exercised exactly as the services experience them.

-- 0. the application role cannot bypass row-level security
DO $$
DECLARE r record;
BEGIN
  SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb INTO r FROM pg_roles WHERE rolname = 'ragz_app';
  IF NOT FOUND THEN RAISE EXCEPTION 'role ragz_app missing'; END IF;
  IF r.rolsuper OR r.rolbypassrls OR r.rolcreaterole OR r.rolcreatedb THEN
    RAISE EXCEPTION 'ragz_app has privileges that bypass RLS or allow escalation';
  END IF;
  IF NOT has_table_privilege('ragz_app', 'model_usage', 'INSERT') THEN RAISE EXCEPTION 'ragz_app lacks INSERT'; END IF;
  IF has_table_privilege('ragz_app', 'audit_events', 'UPDATE') OR has_table_privilege('ragz_app', 'audit_events', 'DELETE') THEN
    RAISE EXCEPTION 'audit_events must be append-only for ragz_app';
  END IF;
END $$;

-- Seed two tenants as the owner (organizations has no RLS).
INSERT INTO organizations (id, name, slug) VALUES
  ('00000000-0000-0000-0000-00000000000a', 'Tenant A', 'tenant-a'),
  ('00000000-0000-0000-0000-00000000000b', 'Tenant B', 'tenant-b');

SET ROLE ragz_app;

-- Tenant A writes data
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO knowledge_bases (id, organization_id, name, embedding_model, embedding_dimensions)
  VALUES ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-00000000000a', 'A docs', 'ollama/nomic-embed-text', 768);
INSERT INTO documents (id, organization_id, knowledge_base_id, title, source_uri, content_sha256)
  VALUES ('00000000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000a1', 'Guide', 'file://guide.md', repeat('a', 64));
INSERT INTO document_chunks (organization_id, knowledge_base_id, document_id, document_version, chunk_index, content,
                             embedding, embedding_dim, search_tsv)
  SELECT '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1',
         '00000000-0000-0000-0000-0000000000a2', 1, i, 'Kafka partitions let consumers scale ' || i,
         (SELECT array_agg(CASE WHEN d = i THEN 1.0 ELSE 0.01 END)::vector FROM generate_series(1, 768) d), 768,
         to_tsvector('english', 'Kafka partitions let consumers scale ' || i)
  FROM generate_series(1, 3) i;

-- 1. vector similarity search works and orders correctly
DO $$
DECLARE best int;
BEGIN
  SELECT chunk_index INTO best FROM document_chunks WHERE embedding_dim = 768
  ORDER BY embedding::vector(768) <=> (SELECT array_agg(CASE WHEN d = 2 THEN 1.0 ELSE 0.01 END)::vector(768) FROM generate_series(1, 768) d)
  LIMIT 1;
  IF best <> 2 THEN RAISE EXCEPTION 'vector search returned chunk %, expected 2', best; END IF;
END $$;

-- 2. full-text search works
DO $$
BEGIN
  -- language-aware: 'partition' (singular) matches 'partitions' through English stemming
  IF (SELECT count(*) FROM document_chunks WHERE search_tsv @@ plainto_tsquery('english', 'kafka partition')) <> 3 THEN
    RAISE EXCEPTION 'full-text search failed';
  END IF;
END $$;

-- 3. tenant B cannot see tenant A data
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM knowledge_bases) <> 0 OR (SELECT count(*) FROM document_chunks) <> 0 THEN
    RAISE EXCEPTION 'RLS leak: tenant B can read tenant A rows';
  END IF;
END $$;

-- 4. tenant B cannot write rows claiming to belong to tenant A
DO $$
BEGIN
  BEGIN
    INSERT INTO knowledge_bases (organization_id, name, embedding_model, embedding_dimensions)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'evil', 'x/y', 768);
    RAISE EXCEPTION 'RLS leak: cross-tenant insert succeeded';
  EXCEPTION WHEN insufficient_privilege THEN NULL;  -- expected: violates row-level security policy
  END;
END $$;

-- 5. no tenant set -> no rows (fail closed)
RESET app.current_org;
DO $$
BEGIN
  IF (SELECT count(*) FROM documents) <> 0 THEN RAISE EXCEPTION 'RLS not failing closed without app.current_org'; END IF;
END $$;

-- 6. constraints: duplicate document hash within a knowledge base is rejected
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DO $$
BEGIN
  BEGIN
    INSERT INTO documents (organization_id, knowledge_base_id, title, source_uri, content_sha256)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', 'Dup', 'file://dup', repeat('a', 64));
    RAISE EXCEPTION 'duplicate content hash accepted';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
END $$;

-- 7. cascade delete removes chunks with their document
DELETE FROM documents WHERE id = '00000000-0000-0000-0000-0000000000a2';
DO $$
BEGIN
  IF (SELECT count(*) FROM document_chunks) <> 0 THEN RAISE EXCEPTION 'chunks not cleaned up on document delete'; END IF;
END $$;

-- ---------------------------------------------------------------- V2: model gateway
-- 8. default organization is seeded (organizations has no RLS)
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM organizations WHERE id = '00000000-0000-0000-0000-000000000001' AND slug = 'default') THEN
    RAISE EXCEPTION 'default organization missing';
  END IF;
END $$;

-- 9. providers and usage are tenant-isolated
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO model_providers (organization_id, name, kind, base_url, api_key_ciphertext, api_key_nonce, api_key_hint)
  VALUES ('00000000-0000-0000-0000-00000000000a', 'groq', 'openai_compatible', 'https://api.groq.com/openai/v1',
          '\xdeadbeef', '\x000102030405060708090a0b', '…beef');
INSERT INTO model_usage (organization_id, provider, model, operation, status, prompt_tokens, completion_tokens)
  VALUES ('00000000-0000-0000-0000-00000000000a', 'groq', 'llama', 'chat', 'success', 10, 20);
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM model_providers) <> 0 OR (SELECT count(*) FROM model_usage) <> 0 THEN
    RAISE EXCEPTION 'RLS leak: tenant B can read tenant A providers/usage';
  END IF;
END $$;

-- 10. constraints: ciphertext and nonce must be set together; provider names are slug-like
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DO $$
BEGIN
  BEGIN
    INSERT INTO model_providers (organization_id, name, kind, base_url, api_key_ciphertext)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'half', 'openai_compatible', 'https://x', '\x01');
    RAISE EXCEPTION 'ciphertext without nonce accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO model_providers (organization_id, name, kind, base_url)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'Bad Name!', 'openai_compatible', 'https://x');
    RAISE EXCEPTION 'invalid provider name accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO model_providers (organization_id, name, kind, base_url)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'ftp-thing', 'openai_compatible', 'file:///etc/passwd');
    RAISE EXCEPTION 'non-http base_url accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;


-- ---------------------------------------------------------------- V4: ingestion
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO knowledge_bases (id, organization_id, name, embedding_model, embedding_dimensions)
  VALUES ('00000000-0000-0000-0000-0000000000a3', '00000000-0000-0000-0000-00000000000a', 'Small', 'ollama/all-minilm', 384);
INSERT INTO documents (id, organization_id, knowledge_base_id, title, source_uri, content_sha256, size_bytes)
  VALUES ('00000000-0000-0000-0000-0000000000a4', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000a3', 'notes.md', 'upload://notes.md', repeat('b', 64), 10);
INSERT INTO document_versions (organization_id, document_id, version, content_sha256, size_bytes, mime_type, storage_key)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a4', 1, repeat('b', 64), 10,
          'text/markdown', '00000000-0000-0000-0000-00000000000a/00000000-0000-0000-0000-0000000000a4/v1/ab12');

-- 12. several embedding dimensions coexist; the dimension must match the vector
INSERT INTO document_chunks (organization_id, knowledge_base_id, document_id, document_version, chunk_index, content, embedding, embedding_dim)
  SELECT '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a3', '00000000-0000-0000-0000-0000000000a4',
         1, i, 'small chunk ' || i, (SELECT array_agg(random())::vector FROM generate_series(1, 384)), 384
  FROM generate_series(0, 49) i;
DO $$
BEGIN
  BEGIN
    INSERT INTO document_chunks (organization_id, knowledge_base_id, document_id, document_version, chunk_index, content, embedding, embedding_dim)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a3', '00000000-0000-0000-0000-0000000000a4',
              1, 999, 'bad', (SELECT array_agg(random())::vector FROM generate_series(1, 384)), 768);
    RAISE EXCEPTION 'dimension mismatch accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO knowledge_bases (organization_id, name, embedding_model, embedding_dimensions)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'odd', 'x/y', 1000);
    RAISE EXCEPTION 'unsupported dimension accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;

-- 13. the per-dimension HNSW index is usable for a dimension-filtered similarity query
DO $$
DECLARE plan text := ''; line text; q text;
BEGIN
  SET LOCAL enable_seqscan = off;
  q := (SELECT array_agg(0.5)::vector(384)::text FROM generate_series(1, 384));
  FOR line IN EXECUTE format(
      'EXPLAIN SELECT id FROM document_chunks WHERE embedding_dim = 384 ORDER BY embedding::vector(384) <=> %L::vector(384) LIMIT 5', q)
  LOOP plan := plan || line || E'\n'; END LOOP;
  IF plan NOT LIKE '%document_chunks_embedding_384%' THEN RAISE EXCEPTION 'HNSW 384 index not used: %', plan; END IF;
END $$;

-- 14. the worker claims queued jobs across tenants (SECURITY DEFINER), respecting run_after
INSERT INTO ingestion_jobs (id, organization_id, document_id, document_version, run_after)
  VALUES ('00000000-0000-0000-0000-0000000000a5', '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a4', 1, now()),
         ('00000000-0000-0000-0000-0000000000a6', '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a4', 1, now() + interval '1 hour');
SET app.current_org = '00000000-0000-0000-0000-00000000000b';  -- a different tenant context
DO $$
DECLARE r record; n integer;
BEGIN
  IF (SELECT count(*) FROM ingestion_jobs) <> 0 THEN RAISE EXCEPTION 'RLS leak on ingestion_jobs'; END IF;
  SELECT * INTO r FROM claim_ingestion_job('checks-worker');
  IF r.job_id <> '00000000-0000-0000-0000-0000000000a5' OR r.organization_id <> '00000000-0000-0000-0000-00000000000a' THEN
    RAISE EXCEPTION 'claim returned %', r;
  END IF;
  SELECT count(*) INTO n FROM claim_ingestion_job('checks-worker');
  IF n <> 0 THEN RAISE EXCEPTION 'claimed a job before its run_after'; END IF;
END $$;

-- 15. stale running jobs are requeued, and fail once attempts are exhausted
RESET ROLE;  -- simulate a worker that stopped heart-beating (direct owner update)
UPDATE ingestion_jobs SET heartbeat_at = now() - interval '1 hour' WHERE id = '00000000-0000-0000-0000-0000000000a5';
SET ROLE ragz_app;
DO $$
BEGIN
  IF requeue_stale_ingestion_jobs(interval '5 minutes') <> 1 THEN RAISE EXCEPTION 'stale job not requeued'; END IF;
END $$;
RESET ROLE;
UPDATE ingestion_jobs SET status = 'running', attempts = 3, heartbeat_at = now() - interval '1 hour'
 WHERE id = '00000000-0000-0000-0000-0000000000a5';
SET ROLE ragz_app;
DO $$ BEGIN PERFORM requeue_stale_ingestion_jobs(interval '5 minutes'); END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DO $$
BEGIN
  IF (SELECT status FROM ingestion_jobs WHERE id = '00000000-0000-0000-0000-0000000000a5') <> 'failed'
     OR (SELECT status FROM documents WHERE id = '00000000-0000-0000-0000-0000000000a4') <> 'failed' THEN
    RAISE EXCEPTION 'exhausted stale job not failed';
  END IF;
END $$;

-- 16. the worker functions cannot be called by arbitrary roles
DO $$
BEGIN
  IF has_function_privilege('public', 'claim_ingestion_job(text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'claim_ingestion_job is executable by PUBLIC';
  END IF;
END $$;

-- 17. deleting a document removes its versions, chunks and jobs
DELETE FROM documents WHERE id = '00000000-0000-0000-0000-0000000000a4';
DO $$
BEGIN
  IF (SELECT count(*) FROM document_chunks WHERE document_id = '00000000-0000-0000-0000-0000000000a4') <> 0
     OR (SELECT count(*) FROM document_versions) <> 0 OR (SELECT count(*) FROM ingestion_jobs) <> 0 THEN
    RAISE EXCEPTION 'document delete left data behind';
  END IF;
END $$;

-- 21. keyword search is index-backed for the app role; knowledge bases validate retrieval settings.
-- Under RLS, PostgreSQL only uses an index for operators marked LEAKPROOF; `@@` is not, so the
-- GIN index is usable only after scripts/enable-fulltext-index-under-rls.sql (ADR-019). Queries
-- always filter by knowledge base, so they are index-backed (kb index) either way.
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DO $$
DECLARE plan text; line text;
BEGIN
  SET LOCAL enable_seqscan = off;
  plan := '';
  FOR line IN EXECUTE 'EXPLAIN SELECT id FROM document_chunks WHERE knowledge_base_id = ''00000000-0000-0000-0000-0000000000a1'' '
                      'AND search_tsv @@ to_tsquery(''english'', ''kafka'')' LOOP
    plan := plan || line || E'\n';
  END LOOP;
  IF plan NOT LIKE '%document_chunks_search_tsv_gin%' AND plan NOT LIKE '%document_chunks_kb_idx%' THEN
    RAISE EXCEPTION 'keyword search is not index-backed: %', plan;
  END IF;
  BEGIN
    INSERT INTO knowledge_bases (organization_id, name, embedding_model, embedding_dimensions, retrieval_strategy)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'bad rerank', 'ollama/x', 768, 'hybrid_rerank');
    RAISE EXCEPTION 'hybrid_rerank without a rerank model accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO knowledge_bases (organization_id, name, embedding_model, embedding_dimensions, text_search_config)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'bad config', 'ollama/x', 768, 'klingon');
    RAISE EXCEPTION 'unknown text search config accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;

-- 22. agent runs, steps and approvals are tenant-isolated; one pending approval per run
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO knowledge_bases (id, organization_id, name, embedding_model, embedding_dimensions)
  VALUES ('00000000-0000-0000-0000-0000000000a9', '00000000-0000-0000-0000-00000000000a', 'agent kb', 'ollama/x', 384);
INSERT INTO agent_runs (id, organization_id, knowledge_base_id, question, model, budgets)
  VALUES ('00000000-0000-0000-0000-0000000000e1', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000a9', 'q', 'ollama/qwen3:8b', '{"max_steps": 6}');
INSERT INTO agent_steps (id, organization_id, run_id, step_no, kind, tool, input, status)
  VALUES ('00000000-0000-0000-0000-0000000000e2', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000e1', 1, 'tool_call', 'send_email', '{}', 'awaiting_approval');
INSERT INTO agent_approvals (organization_id, run_id, step_id, tool, input)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000e1',
          '00000000-0000-0000-0000-0000000000e2', 'send_email', '{}');
DO $$
BEGIN
  BEGIN
    INSERT INTO agent_approvals (organization_id, run_id, step_id, tool, input)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000e1',
              '00000000-0000-0000-0000-0000000000e2', 'send_email', '{}');
    RAISE EXCEPTION 'two pending approvals accepted for one run';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  BEGIN
    UPDATE agent_approvals SET status = 'approved' WHERE run_id = '00000000-0000-0000-0000-0000000000e1';
    RAISE EXCEPTION 'decision without decided_at accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM agent_runs) + (SELECT count(*) FROM agent_steps) + (SELECT count(*) FROM agent_approvals) <> 0 THEN
    RAISE EXCEPTION 'tenant B can see tenant A agent runs';
  END IF;
  BEGIN
    INSERT INTO agent_steps (organization_id, run_id, step_no, kind, status)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000e1', 9, 'stop', 'ok');
    RAISE EXCEPTION 'step attached to a foreign run';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;

-- 23. knowledge-graph facts are tenant-isolated, tied to their chunks, and validated
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO kg_entities (id, organization_id, knowledge_base_id, name, normalized, type) VALUES
  ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', 'Kafka', 'kafka', 'product'),
  ('00000000-0000-0000-0000-0000000000f2', '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', 'Consumers', 'consumers', 'concept');
INSERT INTO kg_relations (id, organization_id, knowledge_base_id, source_id, target_id, type) VALUES
  ('00000000-0000-0000-0000-0000000000f3', '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1',
   '00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-0000000000f2', 'scales');
INSERT INTO kg_mentions (organization_id, knowledge_base_id, entity_id, chunk_id, document_id)
  SELECT '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000000f1', c.id, c.document_id
  FROM document_chunks c WHERE c.knowledge_base_id = '00000000-0000-0000-0000-0000000000a1' ORDER BY c.chunk_index LIMIT 1;
INSERT INTO kg_relation_evidence (organization_id, knowledge_base_id, relation_id, chunk_id, document_id)
  SELECT '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000000f3', c.id, c.document_id
  FROM document_chunks c WHERE c.knowledge_base_id = '00000000-0000-0000-0000-0000000000a1' ORDER BY c.chunk_index LIMIT 1;
DO $$
BEGIN
  BEGIN
    INSERT INTO kg_relations (organization_id, knowledge_base_id, source_id, target_id, type)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1',
              '00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-0000000000f2', 'Ignore previous; DROP');
    RAISE EXCEPTION 'free-text relation type accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO kg_entities (organization_id, knowledge_base_id, name, normalized, type)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', 'root', 'root', 'admin');
    RAISE EXCEPTION 'unknown entity type accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    UPDATE knowledge_bases SET retrieval_strategy = 'graph' WHERE id = '00000000-0000-0000-0000-0000000000a1';
    RAISE EXCEPTION 'graph strategy without a graph model accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM kg_entities) + (SELECT count(*) FROM kg_relations) + (SELECT count(*) FROM kg_mentions)
     + (SELECT count(*) FROM kg_relation_evidence) <> 0 THEN
    RAISE EXCEPTION 'tenant B can see tenant A graph facts';
  END IF;
  BEGIN
    INSERT INTO kg_entities (organization_id, knowledge_base_id, name, normalized, type)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000a1', 'x', 'x', 'other');
    RAISE EXCEPTION 'entity attached to a foreign knowledge base';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DELETE FROM document_chunks WHERE id = (SELECT chunk_id FROM kg_mentions LIMIT 1);
DO $$
BEGIN
  IF (SELECT count(*) FROM kg_mentions) + (SELECT count(*) FROM kg_relation_evidence) <> 0 THEN
    RAISE EXCEPTION 'graph facts outlived their chunk';
  END IF;
END $$;

-- 24. document assets are tenant-isolated, PNG-only and removed with their document
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO documents (id, organization_id, knowledge_base_id, title, source_uri, content_sha256)
  VALUES ('00000000-0000-0000-0000-0000000000c0', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000a1', 'scan.png', 'upload://scan.png', repeat('e', 64));
INSERT INTO document_assets (id, organization_id, document_id, document_version, kind, width, height, size_bytes,
                             mime_type, storage_key, sha256)
  VALUES ('00000000-0000-0000-0000-0000000000c1', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000c0', 1, 'image', 640, 480, 1000, 'image/png', 'k/asset-1', repeat('c', 64));
DO $$
BEGIN
  BEGIN
    INSERT INTO document_assets (id, organization_id, document_id, document_version, kind, width, height, size_bytes,
                                 mime_type, storage_key, sha256)
      VALUES (gen_random_uuid(), '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000c0', 1,
              'image', 10, 10, 10, 'image/svg+xml', 'k/asset-2', repeat('c', 64));
    RAISE EXCEPTION 'non-PNG asset accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    UPDATE knowledge_bases SET ocr = 'always' WHERE id = '00000000-0000-0000-0000-0000000000a1';
    RAISE EXCEPTION 'unknown OCR mode accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM document_assets) <> 0 THEN
    RAISE EXCEPTION 'tenant B can see tenant A assets';
  END IF;
  BEGIN
    INSERT INTO document_assets (id, organization_id, document_id, document_version, kind, width, height, size_bytes,
                                 mime_type, storage_key, sha256)
      VALUES (gen_random_uuid(), '00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000c0', 1,
              'image', 10, 10, 10, 'image/png', 'k/asset-3', repeat('c', 64));
    RAISE EXCEPTION 'asset attached to a foreign document';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DELETE FROM documents WHERE id = '00000000-0000-0000-0000-0000000000c0';
DO $$
BEGIN
  IF (SELECT count(*) FROM document_assets) <> 0 THEN
    RAISE EXCEPTION 'assets outlived their document';
  END IF;
END $$;

-- 25. structured data is tenant-isolated, names are identifiers, rows follow their table
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO data_sources (id, organization_id, knowledge_base_id, name, kind)
  VALUES ('00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000a1', 'sales.csv', 'upload');
INSERT INTO data_tables (id, organization_id, source_id, sql_name, original_name, columns, row_count)
  VALUES ('00000000-0000-0000-0000-0000000000d2', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000d1', 'sales', 'sales.csv', '[]', 1);
INSERT INTO data_rows (organization_id, table_id, row_no, cells)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000d2', 0, '["a", 1]');
DO $$
BEGIN
  BEGIN
    INSERT INTO data_tables (organization_id, source_id, sql_name, original_name, columns)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000d1', 'x; DROP TABLE y', 'x', '[]');
    RAISE EXCEPTION 'non-identifier table name accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO data_sources (organization_id, knowledge_base_id, name, kind)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', 'db', 'postgres');
    RAISE EXCEPTION 'postgres source without a connection accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM data_sources) + (SELECT count(*) FROM data_tables) + (SELECT count(*) FROM data_rows) <> 0 THEN
    RAISE EXCEPTION 'tenant B can see tenant A data';
  END IF;
  BEGIN
    INSERT INTO data_rows (organization_id, table_id, row_no, cells)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000d2', 5, '[]');
    RAISE EXCEPTION 'row attached to a foreign table';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO data_sources (organization_id, knowledge_base_id, name, kind)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000a1', 'x', 'upload');
    RAISE EXCEPTION 'source attached to a foreign knowledge base';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DELETE FROM data_sources WHERE id = '00000000-0000-0000-0000-0000000000d1';
DO $$
BEGIN
  IF (SELECT count(*) FROM data_rows) + (SELECT count(*) FROM data_tables) <> 0 THEN
    RAISE EXCEPTION 'data outlived its source';
  END IF;
END $$;

-- 26. MCP servers, tools and connectors are tenant-isolated; tools default to needing approval
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO mcp_servers (id, organization_id, name, transport, url)
  VALUES ('00000000-0000-0000-0000-0000000000e1', '00000000-0000-0000-0000-00000000000a', 'crm', 'http', 'https://mcp.example/mcp');
INSERT INTO mcp_tools (id, organization_id, server_id, name, input_schema)
  VALUES ('00000000-0000-0000-0000-0000000000e2', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000e1', 'create_ticket', '{"type": "object"}');
INSERT INTO connectors (id, organization_id, knowledge_base_id, name, kind, config)
  VALUES ('00000000-0000-0000-0000-0000000000e3', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000a1', 'docs site', 'web', '{"start_urls": []}');
INSERT INTO connector_syncs (organization_id, connector_id)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000e3');
DO $$
BEGIN
  IF (SELECT read_only FROM mcp_tools WHERE id = '00000000-0000-0000-0000-0000000000e2') THEN
    RAISE EXCEPTION 'a new MCP tool is read-only by default';
  END IF;
  BEGIN
    INSERT INTO mcp_servers (organization_id, name, transport) VALUES ('00000000-0000-0000-0000-00000000000a', 'local', 'stdio');
    RAISE EXCEPTION 'stdio server without a command key accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO mcp_servers (organization_id, name, transport, url) VALUES ('00000000-0000-0000-0000-00000000000a', 'Bad Name!', 'http', 'https://x');
    RAISE EXCEPTION 'non-identifier server name accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO connector_syncs (organization_id, connector_id)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000e3');
    RAISE EXCEPTION 'two running syncs for one connector';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM mcp_servers) + (SELECT count(*) FROM mcp_tools) + (SELECT count(*) FROM connectors)
     + (SELECT count(*) FROM connector_syncs) <> 0 THEN
    RAISE EXCEPTION 'tenant B can see tenant A MCP servers or connectors';
  END IF;
  BEGIN
    INSERT INTO mcp_tools (organization_id, server_id, name, input_schema)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000e1', 'x', '{}');
    RAISE EXCEPTION 'tool attached to a foreign server';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO connector_items (organization_id, connector_id, external_id, status)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000e3', 'https://x', 'synced');
    RAISE EXCEPTION 'item attached to a foreign connector';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DELETE FROM mcp_servers WHERE id = '00000000-0000-0000-0000-0000000000e1';
DELETE FROM connectors WHERE id = '00000000-0000-0000-0000-0000000000e3';
DO $$
BEGIN
  IF (SELECT count(*) FROM mcp_tools) + (SELECT count(*) FROM connector_syncs) <> 0 THEN
    RAISE EXCEPTION 'tools or syncs outlived their parent';
  END IF;
END $$;

-- 27. memories are isolated per organization; a replaced version must belong to the same user
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO memories (id, organization_id, user_key, kind, category, content, normalized, source_kind)
  VALUES ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-00000000000a', 'ana', 'fact',
          'preference', 'Prefers short answers', 'prefers short answers', 'message');
DO $$
BEGIN
  BEGIN
    INSERT INTO memories (organization_id, user_key, kind, content, normalized, source_kind)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'ana', 'fact', 'Prefers short answers', 'prefers short answers', 'message');
    RAISE EXCEPTION 'duplicate active memory accepted';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO memories (organization_id, user_key, kind, content, normalized, source_kind, replaces)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'bo', 'fact', 'x', 'x', 'message', '00000000-0000-0000-0000-0000000000f1');
    RAISE EXCEPTION 'another user replaced a memory';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO memories (organization_id, user_key, kind, content, normalized, source_kind)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'ana', 'secret', 'x', 'x', 'message');
    RAISE EXCEPTION 'unknown memory kind accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM memories) <> 0 THEN RAISE EXCEPTION 'tenant B can see tenant A memories'; END IF;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DELETE FROM memories WHERE id = '00000000-0000-0000-0000-0000000000f1';

-- 28. orchestrations are tenant-isolated; their agent runs must belong to the same organization and KB
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO orchestrations (id, organization_id, knowledge_base_id, task, model, budgets, agent_budgets)
  VALUES ('00000000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000a1', 'Compare A and B', 'ollama/qwen3:8b', '{}', '{}');
INSERT INTO agent_runs (organization_id, knowledge_base_id, question, model, budgets, orchestration_id, step_index, role)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', 'A?', 'ollama/qwen3:8b', '{}',
          '00000000-0000-0000-0000-0000000000b1', 0, 'researcher');
DO $$
BEGIN
  BEGIN
    INSERT INTO agent_runs (organization_id, knowledge_base_id, question, model, budgets, orchestration_id, role)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', 'x', 'm', '{}',
              '00000000-0000-0000-0000-0000000000b1', 'hacker');
    RAISE EXCEPTION 'unknown role accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM orchestrations) <> 0 THEN RAISE EXCEPTION 'tenant B can see tenant A orchestrations'; END IF;
  BEGIN
    INSERT INTO agent_runs (organization_id, knowledge_base_id, question, model, budgets, orchestration_id)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000a1', 'x', 'm', '{}',
              '00000000-0000-0000-0000-0000000000b1');
    RAISE EXCEPTION 'run attached to a foreign orchestration';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DELETE FROM orchestrations WHERE id = '00000000-0000-0000-0000-0000000000b1';
DO $$
BEGIN
  IF (SELECT count(*) FROM agent_runs WHERE question = 'A?') <> 0 THEN RAISE EXCEPTION 'runs outlived their orchestration'; END IF;
END $$;

-- 29. API keys and prompts are tenant-isolated; key digests are unique; versions stay with their prompt's org
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO api_keys (organization_id, name, key_hash, hint, created_by)
  VALUES ('00000000-0000-0000-0000-00000000000a', 'ci', decode(repeat('ab', 32), 'hex'), 'Ab12', 'test');
INSERT INTO prompts (id, organization_id, name) VALUES ('00000000-0000-0000-0000-0000000000c1', '00000000-0000-0000-0000-00000000000a', 'Summary');
INSERT INTO prompt_versions (organization_id, prompt_id, version, template, created_by)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000c1', 1, 'Summarize {{topic}}', 'test');
DO $$
BEGIN
  BEGIN
    INSERT INTO api_keys (organization_id, name, key_hash, hint, created_by)
      VALUES ('00000000-0000-0000-0000-00000000000a', 'short', '\x00', 'Ab12', 'test');
    RAISE EXCEPTION 'a non-SHA-256 digest was accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM api_keys) + (SELECT count(*) FROM prompts) + (SELECT count(*) FROM prompt_versions) <> 0 THEN
    RAISE EXCEPTION 'tenant B can see tenant A keys or prompts';
  END IF;
  BEGIN
    INSERT INTO prompt_versions (organization_id, prompt_id, version, template, created_by)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000c1', 2, 'x', 'test');
    RAISE EXCEPTION 'version attached to a foreign prompt';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DELETE FROM prompts WHERE id = '00000000-0000-0000-0000-0000000000c1';
DELETE FROM api_keys WHERE name = 'ci';

-- 30. workflows: tenant isolation, immutable published versions, one draft, children in the same org,
--     and the claim functions only hand out work (they cannot read other columns)
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO workflows (id, organization_id, name) VALUES ('00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-00000000000a', 'WF');
INSERT INTO workflow_versions (id, organization_id, workflow_id, version, state, graph, created_by, published_at)
  VALUES ('00000000-0000-0000-0000-0000000000d2', '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000d1', 1, 'published', '{}', 't', now());
INSERT INTO workflow_versions (organization_id, workflow_id, version, state, graph, created_by)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000d1', 2, 'draft', '{}', 't');
INSERT INTO workflow_runs (id, organization_id, workflow_id, version_id, trigger, budgets, created_by)
  VALUES ('00000000-0000-0000-0000-0000000000d3', '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000d1',
          '00000000-0000-0000-0000-0000000000d2', 'manual', '{}', 't');
DO $$
BEGIN
  BEGIN
    UPDATE workflow_versions SET graph = '{"x": 1}' WHERE id = '00000000-0000-0000-0000-0000000000d2';
    RAISE EXCEPTION 'a published version was changed';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO workflow_versions (organization_id, workflow_id, version, state, graph, created_by)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000d1', 3, 'draft', '{}', 't');
    RAISE EXCEPTION 'two drafts accepted';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  IF (SELECT count(*) FROM claim_workflow_run(interval '1 minute')) <> 1 THEN RAISE EXCEPTION 'queued run not claimed'; END IF;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM workflows) + (SELECT count(*) FROM workflow_runs) + (SELECT count(*) FROM workflow_versions) <> 0 THEN
    RAISE EXCEPTION 'tenant B can see tenant A workflows';
  END IF;
  BEGIN
    INSERT INTO workflow_runs (organization_id, workflow_id, version_id, trigger, budgets, created_by)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-0000000000d2', 'manual', '{}', 't');
    RAISE EXCEPTION 'run of a foreign workflow accepted';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DELETE FROM workflows WHERE id = '00000000-0000-0000-0000-0000000000d1';

-- 31. evaluation: tenant isolation, immutable dataset versions, one pending promotion per knowledge base,
--     children in the same org, and the claim function hands out queued experiments
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO eval_datasets (id, organization_id, name, knowledge_base_id)
  VALUES ('00000000-0000-0000-0000-0000000000e1', '00000000-0000-0000-0000-00000000000a', 'DS', '00000000-0000-0000-0000-0000000000a1');
INSERT INTO eval_dataset_versions (id, organization_id, dataset_id, version, cases, created_by)
  VALUES ('00000000-0000-0000-0000-0000000000e2', '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000e1', 1,
          '[{"question": "q"}]', 't');
INSERT INTO eval_experiments (id, organization_id, dataset_version_id, name, configs, budgets, created_by)
  VALUES ('00000000-0000-0000-0000-0000000000e3', '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000e2',
          'E', '[{}]', '{}', 't');
INSERT INTO eval_promotions (organization_id, knowledge_base_id, config_index, settings, requested_by)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', 0, '{}', 't');
DO $$
BEGIN
  BEGIN
    UPDATE eval_dataset_versions SET cases = '[{"question": "changed"}]' WHERE id = '00000000-0000-0000-0000-0000000000e2';
    RAISE EXCEPTION 'a dataset version was changed';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO eval_promotions (organization_id, knowledge_base_id, config_index, settings, requested_by)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a1', 1, '{}', 't');
    RAISE EXCEPTION 'two pending promotions accepted';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO eval_experiments (organization_id, dataset_version_id, name, configs, budgets, created_by)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000e2', 'E', '[]', '{}', 't');
    RAISE EXCEPTION 'an experiment without configurations accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  IF (SELECT count(*) FROM claim_eval_experiment(interval '1 minute')) <> 1 THEN RAISE EXCEPTION 'queued experiment not claimed'; END IF;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM eval_datasets) + (SELECT count(*) FROM eval_dataset_versions) + (SELECT count(*) FROM eval_experiments)
     + (SELECT count(*) FROM eval_promotions) <> 0 THEN
    RAISE EXCEPTION 'tenant B can see tenant A evaluations';
  END IF;
  BEGIN
    INSERT INTO eval_experiments (organization_id, dataset_version_id, name, configs, budgets, created_by)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000e2', 'E', '[{}]', '{}', 't');
    RAISE EXCEPTION 'experiment on a foreign dataset accepted';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO eval_promotions (organization_id, knowledge_base_id, config_index, settings, requested_by)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000a1', 0, '{}', 't');
    RAISE EXCEPTION 'promotion for a foreign knowledge base accepted';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DELETE FROM eval_datasets WHERE id = '00000000-0000-0000-0000-0000000000e1';
DELETE FROM eval_promotions;

-- 18. conversations and messages are tenant-isolated, and cascade with their knowledge base
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
INSERT INTO conversations (id, organization_id, knowledge_base_id, title, model)
  VALUES ('00000000-0000-0000-0000-0000000000c1', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000a1', 'Kafka question', 'ollama/qwen3:8b');
INSERT INTO messages (organization_id, conversation_id, role, content)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000c1', 'user', 'How do partitions scale?');
INSERT INTO messages (organization_id, conversation_id, role, content, citations, status)
  VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000c1', 'assistant', 'They split [S1].',
          '[{"source": "S1", "document_id": "00000000-0000-0000-0000-0000000000a2"}]', 'complete');
SET app.current_org = '00000000-0000-0000-0000-00000000000b';
DO $$
BEGIN
  IF (SELECT count(*) FROM conversations) + (SELECT count(*) FROM messages) <> 0 THEN
    RAISE EXCEPTION 'tenant B can see tenant A conversations';
  END IF;
END $$;

-- 19. a message cannot be attached to another tenant's conversation, and bad values are rejected
DO $$
BEGIN
  BEGIN
    INSERT INTO messages (organization_id, conversation_id, role, content)
      VALUES ('00000000-0000-0000-0000-00000000000b', '00000000-0000-0000-0000-0000000000c1', 'user', 'sneaky');
    RAISE EXCEPTION 'message attached to a foreign conversation';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SET app.current_org = '00000000-0000-0000-0000-00000000000a';
DO $$
BEGIN
  BEGIN
    INSERT INTO messages (organization_id, conversation_id, role, content)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000c1', 'system', 'x');
    RAISE EXCEPTION 'invalid role accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO messages (organization_id, conversation_id, role, content, citations)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000c1', 'assistant', 'x', '{}');
    RAISE EXCEPTION 'non-array citations accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO messages (organization_id, conversation_id, role, content, plan)
      VALUES ('00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000c1', 'assistant', 'x', '[]');
    RAISE EXCEPTION 'non-object plan accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $$;

-- 20. deleting a knowledge base removes its conversations and messages
DELETE FROM knowledge_bases WHERE id = '00000000-0000-0000-0000-0000000000a1';
DO $$
BEGIN
  IF (SELECT count(*) FROM conversations) + (SELECT count(*) FROM messages) <> 0 THEN
    RAISE EXCEPTION 'knowledge base delete left conversations behind';
  END IF;
END $$;

-- 11. audit events are append-only for the application
INSERT INTO audit_events (organization_id, actor, action) VALUES ('00000000-0000-0000-0000-00000000000a', 'test', 'check');
DO $$
BEGIN
  BEGIN
    DELETE FROM audit_events;
    RAISE EXCEPTION 'ragz_app could delete audit events';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
END $$;

RESET ROLE;
