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
INSERT INTO knowledge_bases (id, organization_id, name)
  VALUES ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-00000000000a', 'A docs');
INSERT INTO documents (id, organization_id, knowledge_base_id, title, source_uri, content_sha256)
  VALUES ('00000000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-00000000000a',
          '00000000-0000-0000-0000-0000000000a1', 'Guide', 'file://guide.md', repeat('a', 64));
INSERT INTO document_chunks (organization_id, document_id, chunk_index, content, embedding)
  SELECT '00000000-0000-0000-0000-00000000000a', '00000000-0000-0000-0000-0000000000a2', i,
         'Kafka partitions let consumers scale ' || i,
         (SELECT array_agg(CASE WHEN d = i THEN 1.0 ELSE 0.01 END)::vector(768) FROM generate_series(1, 768) d)
  FROM generate_series(1, 3) i;

-- 1. vector similarity search works and orders correctly
DO $$
DECLARE best int;
BEGIN
  SELECT chunk_index INTO best FROM document_chunks
  ORDER BY embedding <=> (SELECT array_agg(CASE WHEN d = 2 THEN 1.0 ELSE 0.01 END)::vector(768) FROM generate_series(1, 768) d)
  LIMIT 1;
  IF best <> 2 THEN RAISE EXCEPTION 'vector search returned chunk %, expected 2', best; END IF;
END $$;

-- 2. full-text search works
DO $$
BEGIN
  IF (SELECT count(*) FROM document_chunks WHERE content_tsv @@ plainto_tsquery('simple', 'kafka partitions')) <> 3 THEN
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
    INSERT INTO knowledge_bases (organization_id, name) VALUES ('00000000-0000-0000-0000-00000000000a', 'evil');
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
