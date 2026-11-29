-- V11: structured data (v0.11). Tables uploaded as CSV/XLSX, or imported read-only from an external
-- PostgreSQL database, attached to a knowledge base. Queries never run here or against the external
-- database: allow-listed tables and columns are loaded into an in-memory, authorizer-guarded SQLite per query.

CREATE TABLE data_sources (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id       uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id     uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    name                  text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    kind                  text NOT NULL CHECK (kind IN ('upload', 'postgres')),
    -- external PostgreSQL only: the connection string, AES-256-GCM encrypted, bound to org + source id
    connection_ciphertext bytea,
    connection_nonce      bytea,
    connection_hint       text CHECK (length(connection_hint) <= 300),  -- host:port/db as user@ (never the password)
    status                text NOT NULL DEFAULT 'ready' CHECK (status IN ('ready', 'failed')),
    error_code            text,
    error_message         text CHECK (length(error_message) <= 1000),
    synced_at             timestamptz,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (knowledge_base_id, name),
    CHECK ((kind = 'postgres') = (connection_ciphertext IS NOT NULL)),
    CHECK ((connection_ciphertext IS NULL) = (connection_nonce IS NULL))
);

CREATE TABLE data_tables (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    source_id         uuid NOT NULL REFERENCES data_sources(id) ON DELETE CASCADE,
    sql_name          text NOT NULL CHECK (sql_name ~ '^[a-z][a-z0-9_]{0,62}$'),  -- the name queries use
    original_name     text NOT NULL CHECK (length(original_name) BETWEEN 1 AND 300),
    -- [{"name": sql identifier, "original": header, "type": "integer|real|text", "allowed": bool}]
    columns           jsonb NOT NULL CHECK (jsonb_typeof(columns) = 'array'),
    enabled           boolean NOT NULL DEFAULT true,  -- allow-listed for queries
    row_count         integer NOT NULL DEFAULT 0 CHECK (row_count >= 0),
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source_id, sql_name)
);

CREATE TABLE data_rows (
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    table_id          uuid NOT NULL REFERENCES data_tables(id) ON DELETE CASCADE,
    row_no            integer NOT NULL CHECK (row_no >= 0),
    cells             jsonb NOT NULL CHECK (jsonb_typeof(cells) = 'array'),
    PRIMARY KEY (table_id, row_no)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['data_sources', 'data_tables', 'data_rows'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid) '
            'WITH CHECK (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid)', t);
    END LOOP;
END $$;

-- foreign keys are checked without RLS: parents must belong to the same organization
CREATE FUNCTION data_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'data_sources' THEN
        IF NOT EXISTS (SELECT 1 FROM knowledge_bases p WHERE p.id = NEW.knowledge_base_id AND p.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign knowledge base' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'data_tables' THEN
        IF NOT EXISTS (SELECT 1 FROM data_sources p WHERE p.id = NEW.source_id AND p.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign data source' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSE
        IF NOT EXISTS (SELECT 1 FROM data_tables p WHERE p.id = NEW.table_id AND p.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign data table' USING ERRCODE = 'foreign_key_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER data_sources_same_org BEFORE INSERT OR UPDATE OF knowledge_base_id, organization_id ON data_sources
    FOR EACH ROW EXECUTE FUNCTION data_same_org();
CREATE TRIGGER data_tables_same_org BEFORE INSERT OR UPDATE OF source_id, organization_id ON data_tables
    FOR EACH ROW EXECUTE FUNCTION data_same_org();
-- data_rows are written in bulk (COPY) right after their table, in the same transaction and organization;
-- the statement-level check keeps COPY fast while still refusing rows of another organization's table
CREATE FUNCTION data_rows_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM new_rows r WHERE NOT EXISTS (
                 SELECT 1 FROM data_tables t WHERE t.id = r.table_id AND t.organization_id = r.organization_id)) THEN
        RAISE EXCEPTION 'foreign data table' USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER data_rows_same_org AFTER INSERT ON data_rows REFERENCING NEW TABLE AS new_rows
    FOR EACH STATEMENT EXECUTE FUNCTION data_rows_same_org();
