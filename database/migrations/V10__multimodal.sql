-- V10: multimodal RAG (v0.10). OCR for pages without a text layer and for images, structured tables, and
-- optional image descriptions by a vision model. Images are stored as assets of a document version
-- (re-encoded PNG under generated keys); chunks reference them from their metadata.

ALTER TABLE knowledge_bases
    ADD COLUMN ocr text NOT NULL DEFAULT 'auto' CHECK (ocr IN ('off', 'auto')),
    ADD COLUMN vision_model text CHECK (vision_model IS NULL OR length(vision_model) BETWEEN 3 AND 200);

ALTER TABLE documents
    ADD COLUMN media jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(media) = 'object');

ALTER TABLE ingestion_jobs DROP CONSTRAINT ingestion_jobs_stage_check;
ALTER TABLE ingestion_jobs ADD CONSTRAINT ingestion_jobs_stage_check
    CHECK (stage IN ('extracting', 'chunking', 'media', 'embedding', 'graph', 'storing'));

CREATE TABLE document_assets (
    id                uuid PRIMARY KEY,
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    document_id       uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    document_version  integer NOT NULL CHECK (document_version >= 1),
    kind              text NOT NULL CHECK (kind IN ('image', 'page')),  -- an embedded/uploaded image, or a scanned page
    page_number       integer CHECK (page_number IS NULL OR page_number >= 1),
    width             integer NOT NULL CHECK (width BETWEEN 1 AND 20000),
    height            integer NOT NULL CHECK (height BETWEEN 1 AND 20000),
    size_bytes        bigint NOT NULL CHECK (size_bytes > 0),
    mime_type         text NOT NULL CHECK (mime_type = 'image/png'),  -- always re-encoded by the server
    storage_key       text NOT NULL UNIQUE,
    sha256            text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX document_assets_document_idx ON document_assets (document_id, document_version);

ALTER TABLE document_assets ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_assets FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON document_assets
    USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid);

CREATE FUNCTION document_assets_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM documents d WHERE d.id = NEW.document_id AND d.organization_id = NEW.organization_id) THEN
        RAISE EXCEPTION 'document % does not belong to organization %', NEW.document_id, NEW.organization_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER document_assets_same_org BEFORE INSERT OR UPDATE OF document_id, organization_id ON document_assets
    FOR EACH ROW EXECUTE FUNCTION document_assets_same_org();
