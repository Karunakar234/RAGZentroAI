-- V15 (v0.15): organization API keys and the prompt library.

-- API keys. The key itself is never stored: only its SHA-256 digest. A key reads
-- "rgz_<organization id as 32 hex>_<secret>", so the gateway knows the organization BEFORE the lookup and
-- runs it under that organization's RLS context: a key naming another organization simply finds nothing,
-- and no cross-tenant lookup function is needed.
CREATE TABLE api_keys (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name            text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    key_hash        bytea NOT NULL UNIQUE CHECK (length(key_hash) = 32),
    hint            text NOT NULL CHECK (hint ~ '^[A-Za-z0-9]{4}$'),  -- last 4 characters, for recognition
    created_by      text NOT NULL CHECK (length(created_by) BETWEEN 1 AND 100),
    created_at      timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz,
    last_used_at    timestamptz,
    revoked_at      timestamptz,
    CHECK (expires_at IS NULL OR expires_at > created_at)
);
CREATE INDEX api_keys_org ON api_keys (organization_id, created_at DESC);

ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE api_keys FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON api_keys
    USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid);

-- Prompt templates, versioned. A template is user text with {{variables}}; it is rendered into the USER
-- message of chat and agent runs, never into the system prompt, so it cannot change the platform's rules.
CREATE TABLE prompts (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name            text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    description     text CHECK (description IS NULL OR length(description) <= 500),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name)
);

CREATE TABLE prompt_versions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    prompt_id       uuid NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
    version         integer NOT NULL CHECK (version >= 1),
    template        text NOT NULL CHECK (length(template) BETWEEN 1 AND 8000),
    variables       jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(variables) = 'array'),
    note            text CHECK (note IS NULL OR length(note) <= 200),
    created_by      text NOT NULL CHECK (length(created_by) BETWEEN 1 AND 100),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (prompt_id, version)
);

ALTER TABLE prompts ENABLE ROW LEVEL SECURITY;
ALTER TABLE prompts FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON prompts
    USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid);
ALTER TABLE prompt_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE prompt_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON prompt_versions
    USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid);

CREATE FUNCTION prompt_version_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM prompts p WHERE p.id = NEW.prompt_id AND p.organization_id = NEW.organization_id) THEN
        RAISE EXCEPTION 'foreign prompt' USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER prompt_versions_same_org BEFORE INSERT OR UPDATE OF prompt_id, organization_id ON prompt_versions
    FOR EACH ROW EXECUTE FUNCTION prompt_version_same_org();

