-- RAGZentro AI · V2: universal model gateway
-- Provider registry (encrypted credentials) and per-request usage accounting.

-- ---------------------------------------------------------------- default organization
-- Until OIDC lands (v0.18) every request runs as this organization. Fixed id so services can
-- reference it without a lookup. Real organizations are created alongside it later.
INSERT INTO organizations (id, name, slug)
VALUES ('00000000-0000-0000-0000-000000000001', 'Default organization', 'default')
ON CONFLICT (id) DO NOTHING;

-- ---------------------------------------------------------------- providers
CREATE TABLE model_providers (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name                text NOT NULL CHECK (name ~ '^[a-z0-9][a-z0-9-]{1,39}$'),  -- used as the model prefix: "<name>/<model>"
    kind                text NOT NULL CHECK (kind IN ('ollama', 'openai_compatible')),
    base_url            text NOT NULL CHECK (base_url ~ '^https?://'),
    -- AES-256-GCM ciphertext of the API key. The plaintext is never stored, returned or logged.
    api_key_ciphertext  bytea,
    api_key_nonce       bytea,
    api_key_hint        text CHECK (api_key_hint IS NULL OR length(api_key_hint) <= 8),  -- e.g. "…a1b2"
    enabled             boolean NOT NULL DEFAULT true,
    -- Optional user-supplied prices, USD per 1M tokens: {"gpt-x": {"input": 0.5, "output": 1.5}}
    pricing             jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(pricing) = 'object'),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name),
    CHECK ((api_key_ciphertext IS NULL) = (api_key_nonce IS NULL))
);

-- ---------------------------------------------------------------- usage
CREATE TABLE model_usage (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    provider           text NOT NULL,
    model              text NOT NULL,
    operation          text NOT NULL CHECK (operation IN ('chat', 'embedding')),
    status             text NOT NULL CHECK (status IN ('success', 'error', 'cancelled')),
    prompt_tokens      integer NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens  integer NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
    tokens_estimated   boolean NOT NULL DEFAULT false,   -- true when the provider did not report usage
    cost_usd           numeric(14, 8) CHECK (cost_usd IS NULL OR cost_usd >= 0),  -- NULL = unknown price
    latency_ms         integer CHECK (latency_ms >= 0),
    fallback_from      text,                             -- model that failed before this one answered
    error_type         text,
    correlation_id     text,
    created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX model_usage_org_time_idx ON model_usage (organization_id, created_at DESC);

-- ---------------------------------------------------------------- tenant isolation
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['model_providers', 'model_usage'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid) '
            'WITH CHECK (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid)', t);
    END LOOP;
END $$;
