-- V5: conversational RAG (v0.4). Conversations over one knowledge base and their messages.
-- Citations are stored as a JSON snapshot (document, version, chunk, page, headings, excerpt, score)
-- so an answer stays explainable after its documents are re-indexed or deleted.

CREATE TABLE conversations (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    title             text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    model             text NOT NULL CHECK (length(model) BETWEEN 3 AND 200),
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX conversations_org_updated_idx ON conversations (organization_id, updated_at DESC);
CREATE INDEX conversations_kb_idx ON conversations (knowledge_base_id);

CREATE TABLE messages (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    conversation_id  uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             text NOT NULL CHECK (role IN ('user', 'assistant')),
    content          text NOT NULL CHECK (length(content) <= 200000),
    -- assistant only: the standalone query used for retrieval, the citations and the outcome
    standalone_query text,
    citations        jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(citations) = 'array'),
    status           text NOT NULL DEFAULT 'complete'
                     CHECK (status IN ('complete', 'insufficient_evidence', 'error', 'cancelled')),
    model            text,
    error_code       text,
    usage            jsonb,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX messages_conversation_idx ON messages (conversation_id, created_at);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['conversations', 'messages'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid) '
            'WITH CHECK (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid)', t);
    END LOOP;
END $$;

-- a message must belong to a conversation of the same organization
CREATE FUNCTION messages_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM conversations c WHERE c.id = NEW.conversation_id
                   AND c.organization_id = NEW.organization_id) THEN
        RAISE EXCEPTION 'conversation % does not belong to organization %', NEW.conversation_id, NEW.organization_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER messages_same_org BEFORE INSERT OR UPDATE OF conversation_id, organization_id ON messages
    FOR EACH ROW EXECUTE FUNCTION messages_same_org();
