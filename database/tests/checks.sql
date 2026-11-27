-- Behavioural checks for the schema. Every block raises an exception on failure.
DROP ROLE IF EXISTS ragz_app_check;
-- Runs as a NON-owner role so RLS is exercised exactly as the application will see it.

CREATE ROLE ragz_app_check NOLOGIN;
GRANT USAGE ON SCHEMA public TO ragz_app_check;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO ragz_app_check;

-- Seed two tenants as the owner (organizations has no RLS).
INSERT INTO organizations (id, name, slug) VALUES
  ('00000000-0000-0000-0000-00000000000a', 'Tenant A', 'tenant-a'),
  ('00000000-0000-0000-0000-00000000000b', 'Tenant B', 'tenant-b');

SET ROLE ragz_app_check;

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

RESET ROLE;
DROP OWNED BY ragz_app_check;
DROP ROLE ragz_app_check;
