-- V12: connectors and MCP (v0.12).
-- * mcp_servers / mcp_tools: MCP servers an organization connected (remote Streamable HTTP by URL, or a local
--   stdio server chosen by key from the operator's allow-list) and the tools they offer. A tool counts as
--   having side effects until an administrator marks it read-only: the agent then needs a stored approval.
-- * connectors / connector_items / connector_syncs: sources (web pages, GitHub repositories, local folders) that
--   sync into a knowledge base as versioned documents, with one row per synced item and one per sync run.

CREATE TABLE mcp_servers (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name              text NOT NULL CHECK (name ~ '^[a-z][a-z0-9_]{0,39}$'),  -- prefixes tool names: mcp_<name>_<tool>
    transport         text NOT NULL CHECK (transport IN ('http', 'stdio')),
    url               text CHECK (length(url) <= 2000),            -- http only
    command_key       text CHECK (command_key ~ '^[a-z0-9_-]{1,64}$'),  -- stdio only: key into RAGZ_MCP_STDIO_SERVERS
    -- http only, optional: a bearer token, AES-256-GCM encrypted, bound to org + server id + purpose
    token_ciphertext  bytea,
    token_nonce       bytea,
    token_hint        text CHECK (length(token_hint) <= 20),
    enabled           boolean NOT NULL DEFAULT true,
    status            text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'ok', 'failed')),
    error_code        text,
    error_message     text CHECK (length(error_message) <= 1000),
    protocol_version  text CHECK (length(protocol_version) <= 20),
    server_info       jsonb NOT NULL DEFAULT '{}'::jsonb,
    tools_synced_at   timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name),
    CHECK ((transport = 'http') = (url IS NOT NULL)),
    CHECK ((transport = 'stdio') = (command_key IS NOT NULL)),
    CHECK ((token_ciphertext IS NULL) = (token_nonce IS NULL)),
    CHECK (transport = 'http' OR token_ciphertext IS NULL)
);

CREATE TABLE mcp_tools (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    server_id         uuid NOT NULL REFERENCES mcp_servers(id) ON DELETE CASCADE,
    name              text NOT NULL CHECK (name ~ '^[A-Za-z0-9_.\-/]{1,128}$'),  -- as the server names it
    description       text NOT NULL DEFAULT '' CHECK (length(description) <= 2000),
    input_schema      jsonb NOT NULL CHECK (jsonb_typeof(input_schema) = 'object'),
    annotations       jsonb NOT NULL DEFAULT '{}'::jsonb,  -- the server's hints (readOnlyHint…): shown, never trusted
    enabled           boolean NOT NULL DEFAULT true,
    read_only         boolean NOT NULL DEFAULT false,      -- set by an administrator; false = approval needed
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (server_id, name)
);

CREATE TABLE connectors (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id  uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    name               text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    kind               text NOT NULL CHECK (kind IN ('web', 'github', 'folder')),
    config             jsonb NOT NULL CHECK (jsonb_typeof(config) = 'object'),  -- never secrets
    credential_ciphertext bytea,   -- e.g. a GitHub token, AES-256-GCM, bound to org + connector id + purpose
    credential_nonce   bytea,
    credential_hint    text CHECK (length(credential_hint) <= 20),
    status             text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'syncing', 'ok', 'failed')),
    last_sync_at       timestamptz,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (knowledge_base_id, name),
    CHECK ((credential_ciphertext IS NULL) = (credential_nonce IS NULL))
);

CREATE TABLE connector_items (
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    connector_id      uuid NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
    external_id       text NOT NULL CHECK (length(external_id) BETWEEN 1 AND 2000),  -- URL or path
    document_id       uuid REFERENCES documents(id) ON DELETE SET NULL,
    content_sha256    char(64) CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    version_tag       text CHECK (length(version_tag) <= 200),  -- ETag, git blob sha or mtime: skip unchanged items
    status            text NOT NULL CHECK (status IN ('synced', 'duplicate', 'skipped', 'failed')),
    detail            text CHECK (length(detail) <= 500),
    seen_at           timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (connector_id, external_id)
);

CREATE TABLE connector_syncs (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    connector_id      uuid NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
    status            text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'succeeded', 'failed')),
    counts            jsonb NOT NULL DEFAULT '{}'::jsonb,  -- added, updated, unchanged, deleted, skipped, failed
    error_code        text,
    error_message     text CHECK (length(error_message) <= 1000),
    started_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz
);
-- one running sync per connector
CREATE UNIQUE INDEX connector_syncs_one_running ON connector_syncs (connector_id) WHERE status = 'running';
CREATE INDEX connector_syncs_recent ON connector_syncs (connector_id, started_at DESC);

-- documents remember the connector that produced them (citations show it with the source URL)
ALTER TABLE documents ADD COLUMN connector_id uuid REFERENCES connectors(id) ON DELETE SET NULL;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['mcp_servers', 'mcp_tools', 'connectors', 'connector_items', 'connector_syncs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid) '
            'WITH CHECK (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid)', t);
    END LOOP;
END $$;

-- foreign keys are checked without RLS: parents must belong to the same organization
CREATE FUNCTION v12_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'mcp_tools' THEN
        IF NOT EXISTS (SELECT 1 FROM mcp_servers p WHERE p.id = NEW.server_id AND p.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign MCP server' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'connectors' THEN
        IF NOT EXISTS (SELECT 1 FROM knowledge_bases p WHERE p.id = NEW.knowledge_base_id AND p.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign knowledge base' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'connector_syncs' THEN
        IF NOT EXISTS (SELECT 1 FROM connectors p WHERE p.id = NEW.connector_id AND p.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign connector' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'connector_items' THEN
        IF NOT EXISTS (SELECT 1 FROM connectors p WHERE p.id = NEW.connector_id AND p.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign connector' USING ERRCODE = 'foreign_key_violation';
        END IF;
        IF NEW.document_id IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM documents d WHERE d.id = NEW.document_id AND d.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign document' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'documents' THEN
        IF NEW.connector_id IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM connectors p WHERE p.id = NEW.connector_id AND p.organization_id = NEW.organization_id
                 AND p.knowledge_base_id = NEW.knowledge_base_id) THEN
            RAISE EXCEPTION 'foreign connector' USING ERRCODE = 'foreign_key_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER mcp_tools_same_org BEFORE INSERT OR UPDATE OF server_id, organization_id ON mcp_tools
    FOR EACH ROW EXECUTE FUNCTION v12_same_org();
CREATE TRIGGER connectors_same_org BEFORE INSERT OR UPDATE OF knowledge_base_id, organization_id ON connectors
    FOR EACH ROW EXECUTE FUNCTION v12_same_org();
CREATE TRIGGER connector_items_same_org BEFORE INSERT OR UPDATE OF connector_id, document_id, organization_id
    ON connector_items FOR EACH ROW EXECUTE FUNCTION v12_same_org();
CREATE TRIGGER connector_syncs_same_org BEFORE INSERT OR UPDATE OF connector_id, organization_id ON connector_syncs
    FOR EACH ROW EXECUTE FUNCTION v12_same_org();
CREATE TRIGGER documents_connector_same_org BEFORE INSERT OR UPDATE OF connector_id ON documents
    FOR EACH ROW EXECUTE FUNCTION v12_same_org();

