-- V9: GraphRAG (v0.9). Entities and relations extracted from chunks, each fact linked to the chunks it
-- came from (mentions / relation evidence), so every graph fact can be cited and is removed with its chunks.
-- Communities are derived summaries; they are dropped whenever the graph of their knowledge base changes.

ALTER TABLE knowledge_bases
    ADD COLUMN graph_model text CHECK (graph_model IS NULL OR length(graph_model) BETWEEN 3 AND 200);
ALTER TABLE knowledge_bases DROP CONSTRAINT knowledge_bases_retrieval_strategy_check;
ALTER TABLE knowledge_bases ADD CONSTRAINT knowledge_bases_retrieval_strategy_check
    CHECK (retrieval_strategy IN ('vector', 'keyword', 'hybrid', 'hybrid_rerank', 'graph'));
ALTER TABLE knowledge_bases ADD CONSTRAINT knowledge_bases_graph_check
    CHECK (retrieval_strategy <> 'graph' OR graph_model IS NOT NULL);

ALTER TABLE ingestion_jobs DROP CONSTRAINT ingestion_jobs_stage_check;
ALTER TABLE ingestion_jobs ADD CONSTRAINT ingestion_jobs_stage_check
    CHECK (stage IN ('extracting', 'chunking', 'embedding', 'graph', 'storing'));

ALTER TABLE documents
    ADD COLUMN graph_status text NOT NULL DEFAULT 'off'
        CHECK (graph_status IN ('off', 'extracted', 'partial', 'failed')),
    ADD COLUMN graph_chunks_failed integer NOT NULL DEFAULT 0 CHECK (graph_chunks_failed >= 0);

CREATE TABLE kg_entities (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    name              text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    normalized        text NOT NULL CHECK (length(normalized) BETWEEN 1 AND 200),
    type              text NOT NULL CHECK (type IN ('person', 'organization', 'team', 'product', 'project', 'place',
                                                    'event', 'concept', 'document', 'other')),
    created_at        timestamptz NOT NULL DEFAULT now(),
    -- one entity per name: models label the same thing differently across passages (team / organization),
    -- and splitting by type would break the paths graph retrieval follows. The first type seen is kept.
    UNIQUE (knowledge_base_id, normalized)
);

CREATE TABLE kg_relations (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    source_id         uuid NOT NULL REFERENCES kg_entities(id) ON DELETE CASCADE,
    target_id         uuid NOT NULL REFERENCES kg_entities(id) ON DELETE CASCADE,
    type              text NOT NULL CHECK (type ~ '^[a-z][a-z0-9_]{0,39}$'),
    created_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (source_id <> target_id),
    UNIQUE (knowledge_base_id, source_id, target_id, type)
);
CREATE INDEX kg_relations_source_idx ON kg_relations (source_id);
CREATE INDEX kg_relations_target_idx ON kg_relations (target_id);

-- which chunks mention an entity (and what they say about it)
CREATE TABLE kg_mentions (
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    entity_id         uuid NOT NULL REFERENCES kg_entities(id) ON DELETE CASCADE,
    chunk_id          uuid NOT NULL REFERENCES document_chunks(id) ON DELETE CASCADE,
    document_id       uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    description       text CHECK (length(description) <= 500),
    PRIMARY KEY (entity_id, chunk_id)
);
CREATE INDEX kg_mentions_chunk_idx ON kg_mentions (chunk_id);

-- which chunks state a relation
CREATE TABLE kg_relation_evidence (
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    relation_id       uuid NOT NULL REFERENCES kg_relations(id) ON DELETE CASCADE,
    chunk_id          uuid NOT NULL REFERENCES document_chunks(id) ON DELETE CASCADE,
    document_id       uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    description       text CHECK (length(description) <= 500),
    PRIMARY KEY (relation_id, chunk_id)
);
CREATE INDEX kg_relation_evidence_chunk_idx ON kg_relation_evidence (chunk_id);

CREATE TABLE kg_communities (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    title             text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    summary           text NOT NULL CHECK (length(summary) BETWEEN 1 AND 4000),
    entity_ids        uuid[] NOT NULL,
    chunk_ids         uuid[] NOT NULL,  -- the passages the summary was written from (its citations)
    model             text NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX kg_communities_kb_idx ON kg_communities (knowledge_base_id);

CREATE FUNCTION kg_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- runs as the caller, under RLS: another organization's knowledge base is invisible here
    IF NOT EXISTS (SELECT 1 FROM knowledge_bases kb WHERE kb.id = NEW.knowledge_base_id
                   AND kb.organization_id = NEW.organization_id) THEN
        RAISE EXCEPTION 'knowledge base % does not belong to organization %', NEW.knowledge_base_id, NEW.organization_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END $$;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['kg_entities', 'kg_relations', 'kg_mentions', 'kg_relation_evidence', 'kg_communities'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid) '
            'WITH CHECK (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid)', t);
        -- foreign keys are checked without RLS: make sure the knowledge base belongs to the same organization
        EXECUTE format('CREATE TRIGGER %I BEFORE INSERT OR UPDATE OF knowledge_base_id, organization_id ON %I '
                       'FOR EACH ROW EXECUTE FUNCTION kg_same_org()', t || '_same_org', t);
    END LOOP;
END $$;
