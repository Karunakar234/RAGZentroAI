-- V13: AI memory (v0.13). Facts a user stated about themselves, conversation summaries and agent-run
-- episodes, per organization AND per user (the gateway's authenticated principal). Written only from the
-- user's own messages (facts, summaries) or from completed runs (episodes); never from documents or tools.

CREATE TABLE memories (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_key          text NOT NULL CHECK (length(user_key) BETWEEN 1 AND 100),
    kind              text NOT NULL CHECK (kind IN ('fact', 'summary', 'episode')),
    category          text NOT NULL DEFAULT 'other'
                      CHECK (category IN ('preference', 'profile', 'goal', 'constraint', 'other')),
    content           text NOT NULL CHECK (length(content) BETWEEN 1 AND 1000),
    normalized        text NOT NULL,                       -- for de-duplication
    embedding         vector,                              -- dimension depends on embedding_model
    embedding_model   text,
    status            text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded')),
    replaces          uuid REFERENCES memories(id) ON DELETE SET NULL,  -- the older version this one replaced
    source_kind       text NOT NULL CHECK (source_kind IN ('message', 'conversation', 'agent_run', 'user_edit')),
    source_id         uuid,
    use_count         integer NOT NULL DEFAULT 0,
    last_used_at      timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX memories_user_idx ON memories (organization_id, user_key, status, kind);
CREATE UNIQUE INDEX memories_active_dedup ON memories (organization_id, user_key, kind, normalized) WHERE status = 'active';

CREATE TABLE memory_settings (
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_key          text NOT NULL CHECK (length(user_key) BETWEEN 1 AND 100),
    paused            boolean NOT NULL DEFAULT false,      -- nothing is written while paused
    recall            boolean NOT NULL DEFAULT true,       -- memories are added to prompts
    updated_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id, user_key)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['memories', 'memory_settings'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid) '
            'WITH CHECK (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid)', t);
    END LOOP;
END $$;

-- a replaced version must belong to the same organization and user
CREATE FUNCTION memories_same_owner() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.replaces IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM memories m WHERE m.id = NEW.replaces AND m.organization_id = NEW.organization_id
             AND m.user_key = NEW.user_key) THEN
        RAISE EXCEPTION 'foreign memory' USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER memories_same_owner BEFORE INSERT OR UPDATE OF replaces, organization_id, user_key ON memories
    FOR EACH ROW EXECUTE FUNCTION memories_same_owner();
