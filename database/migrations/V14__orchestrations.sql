-- V14: multi-agent orchestration (v0.14). A supervisor plans a task into steps for specialist agents; each
-- step is an ordinary v0.8 agent run linked to its orchestration, so steps, approvals and evidence are
-- stored exactly as before and a run can resume from the database after a restart.

CREATE TABLE orchestrations (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    task              text NOT NULL CHECK (length(task) BETWEEN 1 AND 4000),
    model             text NOT NULL,
    status            text NOT NULL DEFAULT 'planning'
                      CHECK (status IN ('planning', 'awaiting_plan', 'running', 'awaiting_approval', 'succeeded', 'stopped', 'failed')),
    stop_reason       text,
    plan              jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(plan) = 'array'),
    budgets           jsonb NOT NULL,   -- shared by every agent of the orchestration
    agent_budgets     jsonb NOT NULL,   -- the most any one specialist may use
    usage             jsonb NOT NULL DEFAULT '{}'::jsonb,
    options           jsonb NOT NULL DEFAULT '{}'::jsonb,
    answer            text,
    citations         jsonb NOT NULL DEFAULT '[]'::jsonb,
    verification      jsonb,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz
);
CREATE INDEX orchestrations_recent ON orchestrations (organization_id, knowledge_base_id, created_at DESC);

ALTER TABLE agent_runs
    ADD COLUMN orchestration_id uuid REFERENCES orchestrations(id) ON DELETE CASCADE,
    ADD COLUMN step_index integer CHECK (step_index >= 0),
    ADD COLUMN role text CHECK (role IN ('researcher', 'analyst', 'operator', 'verifier'));
CREATE INDEX agent_runs_orchestration ON agent_runs (orchestration_id, step_index);

ALTER TABLE orchestrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE orchestrations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON orchestrations
    USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid);

CREATE FUNCTION orchestration_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'orchestrations' THEN
        IF NOT EXISTS (SELECT 1 FROM knowledge_bases p WHERE p.id = NEW.knowledge_base_id AND p.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign knowledge base' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF NEW.orchestration_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM orchestrations o WHERE o.id = NEW.orchestration_id AND o.organization_id = NEW.organization_id
              AND o.knowledge_base_id = NEW.knowledge_base_id) THEN
        RAISE EXCEPTION 'foreign orchestration' USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER orchestrations_same_org BEFORE INSERT OR UPDATE OF knowledge_base_id, organization_id ON orchestrations
    FOR EACH ROW EXECUTE FUNCTION orchestration_same_org();
CREATE TRIGGER agent_runs_orchestration_same_org BEFORE INSERT OR UPDATE OF orchestration_id ON agent_runs
    FOR EACH ROW EXECUTE FUNCTION orchestration_same_org();
