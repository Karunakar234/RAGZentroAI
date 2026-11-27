-- RAGZentro AI · V1 baseline schema
-- Applied by Flyway (services/api-gateway) and validated by scripts/validate-migrations.sh.
-- Conventions: UUID primary keys, timestamptz, every tenant-owned row carries organization_id,
-- and row-level security (RLS) isolates tenants using the session setting `app.current_org`.

CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------- tenancy & identity
CREATE TABLE organizations (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    slug        text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    external_subject text,                      -- OIDC `sub`, populated when SSO is enabled
    email            text NOT NULL CHECK (position('@' IN email) > 1),
    display_name     text,
    role             text NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'admin', 'member', 'viewer')),
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX users_org_email_uq ON users (organization_id, lower(email));
CREATE UNIQUE INDEX users_external_subject_uq ON users (external_subject) WHERE external_subject IS NOT NULL;

-- ---------------------------------------------------------------- knowledge
CREATE TABLE knowledge_bases (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id      uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name                 text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    description          text,
    embedding_model      text NOT NULL DEFAULT 'nomic-embed-text',
    embedding_dimensions integer NOT NULL DEFAULT 768 CHECK (embedding_dimensions = 768),
    created_by           uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at           timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name)
);

CREATE TABLE documents (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id  uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    title              text NOT NULL,
    source_uri         text NOT NULL,           -- original location; keeps every chunk traceable
    mime_type          text,
    content_sha256     char(64) NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    version            integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    status             text NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'processing', 'indexed', 'failed', 'deleted')),
    error_message      text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (knowledge_base_id, content_sha256)  -- duplicate detection
);
CREATE INDEX documents_kb_status_idx ON documents (knowledge_base_id, status);

CREATE TABLE document_chunks (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    document_id      uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    parent_chunk_id  uuid REFERENCES document_chunks(id) ON DELETE CASCADE,  -- parent-child retrieval
    chunk_index      integer NOT NULL CHECK (chunk_index >= 0),
    content          text NOT NULL,
    token_count      integer CHECK (token_count >= 0),
    page_number      integer,
    metadata         jsonb NOT NULL DEFAULT '{}'::jsonb,
    embedding        vector(768),
    content_tsv      tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, chunk_index)
);
-- Semantic search (cosine) and keyword search (full text) — the two halves of hybrid retrieval.
CREATE INDEX document_chunks_embedding_hnsw ON document_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX document_chunks_tsv_gin ON document_chunks USING gin (content_tsv);
CREATE INDEX document_chunks_document_idx ON document_chunks (document_id);

-- ---------------------------------------------------------------- audit
CREATE TABLE audit_events (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    organization_id  uuid REFERENCES organizations(id) ON DELETE SET NULL,
    actor            text NOT NULL,             -- user id, service name or 'system'
    action           text NOT NULL,
    resource_type    text,
    resource_id      text,
    correlation_id   text,
    details          jsonb NOT NULL DEFAULT '{}'::jsonb,  -- never store secrets or raw document content
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_events_org_time_idx ON audit_events (organization_id, created_at DESC);

-- ---------------------------------------------------------------- tenant isolation (RLS)
-- Application connections must run `SET app.current_org = '<uuid>'` (per transaction) before
-- touching tenant data. FORCE applies the policy to the table owner too, so a missing setting
-- returns zero rows instead of leaking data across tenants.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['users', 'knowledge_bases', 'documents', 'document_chunks'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid) '
            'WITH CHECK (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid)', t);
    END LOOP;
END $$;
