-- V16 (v0.16): visual workflows. A workflow has versions (one editable draft, published versions are
-- immutable); runs execute a published version (or a draft as a test run) in the background, step by step,
-- so a run can resume after a restart. Triggers start runs on a schedule or from a signed webhook.

CREATE TABLE workflows (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name            text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    description     text CHECK (description IS NULL OR length(description) <= 500),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name)
);

CREATE TABLE workflow_versions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    workflow_id     uuid NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    version         integer NOT NULL CHECK (version >= 1),
    state           text NOT NULL CHECK (state IN ('draft', 'published')),
    graph           jsonb NOT NULL CHECK (jsonb_typeof(graph) = 'object'),
    note            text CHECK (note IS NULL OR length(note) <= 200),
    created_by      text NOT NULL CHECK (length(created_by) BETWEEN 1 AND 100),
    created_at      timestamptz NOT NULL DEFAULT now(),
    published_at    timestamptz,
    UNIQUE (workflow_id, version)
);
CREATE UNIQUE INDEX workflow_one_draft ON workflow_versions (workflow_id) WHERE state = 'draft';

CREATE TABLE workflow_runs (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    workflow_id     uuid NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    version_id      uuid NOT NULL REFERENCES workflow_versions(id) ON DELETE CASCADE,
    status          text NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'running', 'awaiting_approval', 'succeeded', 'failed', 'stopped')),
    trigger         text NOT NULL CHECK (trigger IN ('manual', 'api', 'schedule', 'webhook', 'test')),
    input           jsonb NOT NULL DEFAULT '{}'::jsonb,
    output          jsonb,
    error           text,
    budgets         jsonb NOT NULL,
    usage           jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by      text NOT NULL CHECK (length(created_by) BETWEEN 1 AND 100),
    attempts        integer NOT NULL DEFAULT 0,
    created_at      timestamptz NOT NULL DEFAULT now(),
    started_at      timestamptz,
    heartbeat_at    timestamptz,
    finished_at     timestamptz
);
CREATE INDEX workflow_runs_recent ON workflow_runs (organization_id, workflow_id, created_at DESC);
CREATE INDEX workflow_runs_pending ON workflow_runs (status, heartbeat_at) WHERE status IN ('queued', 'running');

CREATE TABLE workflow_run_steps (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    run_id          uuid NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
    node_id         text NOT NULL CHECK (node_id ~ '^[A-Za-z][A-Za-z0-9_-]{0,39}$'),
    node_type       text NOT NULL,
    status          text NOT NULL CHECK (status IN ('ok', 'error', 'skipped', 'waiting', 'denied')),
    output          jsonb,
    usage           jsonb NOT NULL DEFAULT '{}'::jsonb,
    child_kind      text CHECK (child_kind IN ('agent_run', 'orchestration')),
    child_id        uuid,
    duration_ms     integer NOT NULL DEFAULT 0,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, node_id)
);

CREATE TABLE workflow_approvals (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    run_id          uuid NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
    node_id         text NOT NULL,
    request         jsonb NOT NULL,
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'denied')),
    decided_by      text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    decided_at      timestamptz
);
CREATE UNIQUE INDEX workflow_one_pending_approval ON workflow_approvals (run_id) WHERE status = 'pending';

CREATE TABLE workflow_triggers (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    workflow_id       uuid NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    kind              text NOT NULL CHECK (kind IN ('schedule', 'webhook')),
    cron              text CHECK (cron IS NULL OR length(cron) <= 100),
    input             jsonb NOT NULL DEFAULT '{}'::jsonb,
    enabled           boolean NOT NULL DEFAULT true,
    -- webhook signing secret, AES-256-GCM (SecretBox, purpose "webhook"); returned once on creation
    secret_ciphertext bytea,
    secret_nonce      bytea,
    next_run_at       timestamptz,
    last_fired_at     timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CHECK ((kind = 'schedule') = (cron IS NOT NULL)),
    CHECK ((kind = 'webhook') = (secret_ciphertext IS NOT NULL))
);
CREATE INDEX workflow_triggers_due ON workflow_triggers (next_run_at) WHERE kind = 'schedule' AND enabled;

-- replay protection: a webhook signature is accepted once
CREATE TABLE webhook_deliveries (
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    trigger_id      uuid NOT NULL REFERENCES workflow_triggers(id) ON DELETE CASCADE,
    signature_hash  bytea NOT NULL,
    received_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (trigger_id, signature_hash)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['workflows', 'workflow_versions', 'workflow_runs', 'workflow_run_steps',
                             'workflow_approvals', 'workflow_triggers', 'webhook_deliveries'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format($p$CREATE POLICY tenant_isolation ON %I
            USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid)
            WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid)$p$, t);
    END LOOP;
END $$;

-- children must belong to the same organization as their parent
CREATE FUNCTION workflow_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME IN ('workflow_versions', 'workflow_triggers') THEN
        IF NOT EXISTS (SELECT 1 FROM workflows w WHERE w.id = NEW.workflow_id AND w.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign workflow' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'workflow_runs' THEN
        IF NOT EXISTS (SELECT 1 FROM workflow_versions v WHERE v.id = NEW.version_id AND v.workflow_id = NEW.workflow_id
                         AND v.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign workflow version' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME IN ('workflow_run_steps', 'workflow_approvals') THEN
        IF NOT EXISTS (SELECT 1 FROM workflow_runs r WHERE r.id = NEW.run_id AND r.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign workflow run' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'webhook_deliveries' THEN
        IF NOT EXISTS (SELECT 1 FROM workflow_triggers t WHERE t.id = NEW.trigger_id AND t.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign trigger' USING ERRCODE = 'foreign_key_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER workflow_versions_same_org BEFORE INSERT OR UPDATE ON workflow_versions FOR EACH ROW EXECUTE FUNCTION workflow_same_org();
CREATE TRIGGER workflow_triggers_same_org BEFORE INSERT OR UPDATE ON workflow_triggers FOR EACH ROW EXECUTE FUNCTION workflow_same_org();
CREATE TRIGGER workflow_runs_same_org BEFORE INSERT OR UPDATE OF version_id, workflow_id, organization_id ON workflow_runs FOR EACH ROW EXECUTE FUNCTION workflow_same_org();
CREATE TRIGGER workflow_run_steps_same_org BEFORE INSERT OR UPDATE OF run_id, organization_id ON workflow_run_steps FOR EACH ROW EXECUTE FUNCTION workflow_same_org();
CREATE TRIGGER workflow_approvals_same_org BEFORE INSERT OR UPDATE OF run_id, organization_id ON workflow_approvals FOR EACH ROW EXECUTE FUNCTION workflow_same_org();
CREATE TRIGGER webhook_deliveries_same_org BEFORE INSERT ON webhook_deliveries FOR EACH ROW EXECUTE FUNCTION workflow_same_org();

-- published versions are immutable (enforced here, not only in code)
CREATE FUNCTION workflow_version_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.state = 'published' THEN
        RAISE EXCEPTION 'published workflow versions are immutable' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER workflow_versions_immutable BEFORE UPDATE ON workflow_versions FOR EACH ROW EXECUTE FUNCTION workflow_version_immutable();

-- ---------------------------------------------------------------- background functions
-- Like the V4 ingestion worker functions, these are the only cross-tenant operations for workflows: they
-- claim a run or a due schedule and return its organization; all further work is tenant-scoped (RLS).

-- the next queued run, or a running run whose executor stopped heart-beating (crash, restart)
CREATE FUNCTION claim_workflow_run(p_stale_after interval)
RETURNS TABLE (run_id uuid, organization_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    UPDATE workflow_runs r
       SET status = 'running', attempts = r.attempts + 1, heartbeat_at = now(),
           started_at = coalesce(r.started_at, now())
     WHERE r.id = (SELECT q.id FROM workflow_runs q
                    WHERE (q.status = 'queued' OR (q.status = 'running' AND q.heartbeat_at < now() - p_stale_after))
                    ORDER BY q.created_at
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1)
    RETURNING r.id, r.organization_id;
$$;

-- due schedules; each claimed row gets a short lease so another instance does not fire it again
CREATE FUNCTION claim_due_workflow_schedules(p_limit integer)
RETURNS TABLE (trigger_id uuid, organization_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    UPDATE workflow_triggers t
       SET next_run_at = now() + interval '5 minutes'
     WHERE t.id IN (SELECT q.id FROM workflow_triggers q
                     WHERE q.kind = 'schedule' AND q.enabled AND q.next_run_at <= now()
                     ORDER BY q.next_run_at
                     FOR UPDATE SKIP LOCKED
                     LIMIT least(greatest(p_limit, 1), 100))
    RETURNING t.id, t.organization_id;
$$;

REVOKE ALL ON FUNCTION claim_workflow_run(interval) FROM PUBLIC;
REVOKE ALL ON FUNCTION claim_due_workflow_schedules(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION claim_workflow_run(interval) TO ragz_app;
GRANT EXECUTE ON FUNCTION claim_due_workflow_schedules(integer) TO ragz_app;
