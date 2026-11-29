-- V8: agentic RAG (v0.8). Every agent run, each of its steps and every approval decision is stored, so a
-- run can be audited, resumed after an approval, and evaluated later.

CREATE TABLE agent_runs (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    question          text NOT NULL CHECK (length(question) BETWEEN 1 AND 8000),
    model             text NOT NULL CHECK (length(model) BETWEEN 3 AND 200),
    status            text NOT NULL DEFAULT 'running'
                      CHECK (status IN ('running', 'awaiting_approval', 'succeeded', 'stopped', 'failed')),
    stop_reason       text,
    budgets           jsonb NOT NULL CHECK (jsonb_typeof(budgets) = 'object'),
    usage             jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(usage) = 'object'),
    options           jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(options) = 'object'),
    answer            text,
    citations         jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(citations) = 'array'),
    verification      jsonb,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz
);
CREATE INDEX agent_runs_org_created_idx ON agent_runs (organization_id, created_at DESC);
CREATE INDEX agent_runs_kb_idx ON agent_runs (knowledge_base_id);

CREATE TABLE agent_steps (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    run_id           uuid NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    step_no          integer NOT NULL CHECK (step_no >= 1),
    kind             text NOT NULL CHECK (kind IN ('tool_call', 'answer', 'invalid_output', 'refused', 'stop')),
    note             text CHECK (length(note) <= 1000),  -- a one-line public rationale, not hidden reasoning
    tool             text,
    input            jsonb,
    output_summary   text CHECK (length(output_summary) <= 8000),
    -- passages this step contributed as evidence (snapshot; used for the grounded final answer and resume)
    evidence         jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(evidence) = 'array'),
    status           text NOT NULL CHECK (status IN ('ok', 'error', 'refused', 'awaiting_approval', 'denied')),
    duration_ms      integer NOT NULL DEFAULT 0 CHECK (duration_ms >= 0),
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, step_no)
);

CREATE TABLE agent_approvals (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    run_id           uuid NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    step_id          uuid NOT NULL REFERENCES agent_steps(id) ON DELETE CASCADE,
    tool             text NOT NULL,
    input            jsonb NOT NULL,
    status           text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'denied')),
    decided_by       text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    decided_at       timestamptz,
    CHECK ((status = 'pending') = (decided_at IS NULL))
);
-- at most one open approval per run
CREATE UNIQUE INDEX agent_approvals_one_pending ON agent_approvals (run_id) WHERE status = 'pending';

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['agent_runs', 'agent_steps', 'agent_approvals'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid) '
            'WITH CHECK (organization_id = nullif(current_setting(''app.current_org'', true), '''')::uuid)', t);
    END LOOP;
END $$;

-- steps and approvals must belong to a run of the same organization
CREATE FUNCTION agent_child_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM agent_runs r WHERE r.id = NEW.run_id AND r.organization_id = NEW.organization_id) THEN
        RAISE EXCEPTION 'agent run % does not belong to organization %', NEW.run_id, NEW.organization_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER agent_steps_same_org BEFORE INSERT OR UPDATE OF run_id, organization_id ON agent_steps
    FOR EACH ROW EXECUTE FUNCTION agent_child_same_org();
CREATE TRIGGER agent_approvals_same_org BEFORE INSERT OR UPDATE OF run_id, organization_id ON agent_approvals
    FOR EACH ROW EXECUTE FUNCTION agent_child_same_org();
