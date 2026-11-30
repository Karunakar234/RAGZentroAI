-- V17 (v0.17): evaluation and optimization studio. Datasets are versioned (versions are immutable); an
-- experiment runs one dataset version against 1-4 configurations in the background and stores one result per
-- (configuration, question) so it can resume after a restart. Promotions apply a winning configuration to a
-- knowledge base only after a stored human decision and can be rolled back. Gates re-run a saved evaluation
-- (on demand or on a schedule) and fail when metrics fall below thresholds.

CREATE TABLE eval_datasets (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name              text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    description       text CHECK (description IS NULL OR length(description) <= 500),
    knowledge_base_id uuid REFERENCES knowledge_bases(id) ON DELETE SET NULL,  -- default for experiments
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name)
);

CREATE TABLE eval_dataset_versions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    dataset_id      uuid NOT NULL REFERENCES eval_datasets(id) ON DELETE CASCADE,
    version         integer NOT NULL CHECK (version >= 1),
    cases           jsonb NOT NULL CHECK (jsonb_typeof(cases) = 'array' AND jsonb_array_length(cases) BETWEEN 1 AND 500),
    note            text CHECK (note IS NULL OR length(note) <= 200),
    created_by      text NOT NULL CHECK (length(created_by) BETWEEN 1 AND 100),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (dataset_id, version)
);

CREATE TABLE eval_gates (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    dataset_id         uuid NOT NULL REFERENCES eval_datasets(id) ON DELETE CASCADE,
    name               text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    config             jsonb NOT NULL CHECK (jsonb_typeof(config) = 'object'),
    judge_model        text CHECK (judge_model IS NULL OR length(judge_model) BETWEEN 3 AND 200),
    thresholds         jsonb NOT NULL CHECK (jsonb_typeof(thresholds) = 'object'),
    cron               text CHECK (cron IS NULL OR length(cron) <= 100),
    next_run_at        timestamptz,
    enabled            boolean NOT NULL DEFAULT true,
    last_experiment_id uuid,
    created_by         text NOT NULL CHECK (length(created_by) BETWEEN 1 AND 100),
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name)
);
CREATE INDEX eval_gates_due_idx ON eval_gates (next_run_at) WHERE enabled AND cron IS NOT NULL;

CREATE TABLE eval_experiments (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    dataset_version_id uuid NOT NULL REFERENCES eval_dataset_versions(id) ON DELETE CASCADE,
    gate_id            uuid REFERENCES eval_gates(id) ON DELETE SET NULL,
    name               text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    configs            jsonb NOT NULL CHECK (jsonb_typeof(configs) = 'array' AND jsonb_array_length(configs) BETWEEN 1 AND 4),
    judge_model        text CHECK (judge_model IS NULL OR length(judge_model) BETWEEN 3 AND 200),
    budgets            jsonb NOT NULL CHECK (jsonb_typeof(budgets) = 'object'),
    status             text NOT NULL DEFAULT 'queued'
                       CHECK (status IN ('queued', 'running', 'completed', 'failed', 'stopped')),
    summary            jsonb CHECK (summary IS NULL OR jsonb_typeof(summary) = 'object'),
    error              text CHECK (error IS NULL OR length(error) <= 500),
    attempts           integer NOT NULL DEFAULT 0,
    heartbeat_at       timestamptz,
    created_by         text NOT NULL CHECK (length(created_by) BETWEEN 1 AND 100),
    created_at         timestamptz NOT NULL DEFAULT now(),
    started_at         timestamptz,
    finished_at        timestamptz
);
CREATE INDEX eval_experiments_org_idx ON eval_experiments (organization_id, created_at DESC);
CREATE INDEX eval_experiments_queue_idx ON eval_experiments (created_at) WHERE status IN ('queued', 'running');
ALTER TABLE eval_gates ADD CONSTRAINT eval_gates_last_experiment_fk
    FOREIGN KEY (last_experiment_id) REFERENCES eval_experiments(id) ON DELETE SET NULL;

CREATE TABLE eval_results (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    experiment_id   uuid NOT NULL REFERENCES eval_experiments(id) ON DELETE CASCADE,
    config_index    integer NOT NULL CHECK (config_index BETWEEN 0 AND 3),
    case_index      integer NOT NULL CHECK (case_index BETWEEN 0 AND 499),
    status          text NOT NULL CHECK (status IN ('ok', 'error')),
    output          jsonb NOT NULL CHECK (jsonb_typeof(output) = 'object'),
    metrics         jsonb NOT NULL CHECK (jsonb_typeof(metrics) = 'object'),
    usage           jsonb NOT NULL CHECK (jsonb_typeof(usage) = 'object'),
    latency_ms      integer NOT NULL CHECK (latency_ms >= 0),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (experiment_id, config_index, case_index)
);

CREATE TABLE eval_promotions (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    experiment_id     uuid REFERENCES eval_experiments(id) ON DELETE SET NULL,
    config_index      integer NOT NULL CHECK (config_index BETWEEN 0 AND 3),
    settings          jsonb NOT NULL CHECK (jsonb_typeof(settings) = 'object'),
    previous          jsonb CHECK (previous IS NULL OR jsonb_typeof(previous) = 'object'),
    status            text NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'approved', 'denied', 'rolled_back')),
    reason            text CHECK (reason IS NULL OR length(reason) <= 500),
    requested_by      text NOT NULL CHECK (length(requested_by) BETWEEN 1 AND 100),
    decided_by        text CHECK (decided_by IS NULL OR length(decided_by) <= 100),
    decided_at        timestamptz,
    rolled_back_by    text CHECK (rolled_back_by IS NULL OR length(rolled_back_by) <= 100),
    rolled_back_at    timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX eval_promotions_one_pending ON eval_promotions (knowledge_base_id) WHERE status = 'pending';
CREATE INDEX eval_promotions_kb_idx ON eval_promotions (knowledge_base_id, created_at DESC);

-- defaults the chat uses when a request does not set them (k, min_score), written by approved promotions
ALTER TABLE knowledge_bases ADD COLUMN answer_defaults jsonb NOT NULL DEFAULT '{}'::jsonb
    CHECK (jsonb_typeof(answer_defaults) = 'object');

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['eval_datasets', 'eval_dataset_versions', 'eval_gates', 'eval_experiments',
                             'eval_results', 'eval_promotions'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format($p$CREATE POLICY tenant_isolation ON %I
            USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid)
            WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid)$p$, t);
    END LOOP;
END $$;

-- children must belong to the same organization as their parent
CREATE FUNCTION eval_same_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'eval_datasets' THEN
        IF NEW.knowledge_base_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM knowledge_bases k WHERE k.id = NEW.knowledge_base_id AND k.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign knowledge base' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME IN ('eval_dataset_versions', 'eval_gates') THEN
        IF NOT EXISTS (SELECT 1 FROM eval_datasets d WHERE d.id = NEW.dataset_id AND d.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign dataset' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'eval_experiments' THEN
        IF NOT EXISTS (SELECT 1 FROM eval_dataset_versions v WHERE v.id = NEW.dataset_version_id
                         AND v.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign dataset version' USING ERRCODE = 'foreign_key_violation';
        END IF;
        IF NEW.gate_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM eval_gates g WHERE g.id = NEW.gate_id AND g.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign gate' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'eval_results' THEN
        IF NOT EXISTS (SELECT 1 FROM eval_experiments e WHERE e.id = NEW.experiment_id AND e.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign experiment' USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'eval_promotions' THEN
        IF NOT EXISTS (SELECT 1 FROM knowledge_bases k WHERE k.id = NEW.knowledge_base_id AND k.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign knowledge base' USING ERRCODE = 'foreign_key_violation';
        END IF;
        IF NEW.experiment_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM eval_experiments e WHERE e.id = NEW.experiment_id AND e.organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'foreign experiment' USING ERRCODE = 'foreign_key_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER eval_datasets_same_org BEFORE INSERT OR UPDATE OF knowledge_base_id, organization_id ON eval_datasets FOR EACH ROW EXECUTE FUNCTION eval_same_org();
CREATE TRIGGER eval_dataset_versions_same_org BEFORE INSERT ON eval_dataset_versions FOR EACH ROW EXECUTE FUNCTION eval_same_org();
CREATE TRIGGER eval_gates_same_org BEFORE INSERT OR UPDATE OF dataset_id, organization_id ON eval_gates FOR EACH ROW EXECUTE FUNCTION eval_same_org();
CREATE TRIGGER eval_experiments_same_org BEFORE INSERT OR UPDATE OF dataset_version_id, gate_id, organization_id ON eval_experiments FOR EACH ROW EXECUTE FUNCTION eval_same_org();
CREATE TRIGGER eval_results_same_org BEFORE INSERT OR UPDATE OF experiment_id, organization_id ON eval_results FOR EACH ROW EXECUTE FUNCTION eval_same_org();
CREATE TRIGGER eval_promotions_same_org BEFORE INSERT OR UPDATE OF knowledge_base_id, experiment_id, organization_id ON eval_promotions FOR EACH ROW EXECUTE FUNCTION eval_same_org();

-- dataset versions are immutable (enforced here, not only in code)
CREATE FUNCTION eval_dataset_version_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'evaluation dataset versions are immutable' USING ERRCODE = 'check_violation';
END $$;
CREATE TRIGGER eval_dataset_versions_immutable BEFORE UPDATE ON eval_dataset_versions FOR EACH ROW EXECUTE FUNCTION eval_dataset_version_immutable();

-- ---------------------------------------------------------------- background functions
-- Same pattern as V4/V16: the only cross-tenant operations; they hand out an id and its organization, all
-- further work is tenant-scoped (RLS).
CREATE FUNCTION claim_eval_experiment(p_stale_after interval)
RETURNS TABLE (experiment_id uuid, organization_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    UPDATE eval_experiments e
       SET status = 'running', attempts = e.attempts + 1, heartbeat_at = now(),
           started_at = coalesce(e.started_at, now())
     WHERE e.id = (SELECT q.id FROM eval_experiments q
                    WHERE (q.status = 'queued' OR (q.status = 'running' AND q.heartbeat_at < now() - p_stale_after))
                    ORDER BY q.created_at
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1)
    RETURNING e.id, e.organization_id;
$$;

CREATE FUNCTION claim_due_eval_gates(p_limit integer)
RETURNS TABLE (gate_id uuid, organization_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    UPDATE eval_gates g
       SET next_run_at = now() + interval '5 minutes'
     WHERE g.id IN (SELECT q.id FROM eval_gates q
                     WHERE q.enabled AND q.cron IS NOT NULL AND q.next_run_at <= now()
                     ORDER BY q.next_run_at
                     FOR UPDATE SKIP LOCKED
                     LIMIT least(greatest(p_limit, 1), 100))
    RETURNING g.id, g.organization_id;
$$;

REVOKE ALL ON FUNCTION claim_eval_experiment(interval) FROM PUBLIC;
REVOKE ALL ON FUNCTION claim_due_eval_gates(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION claim_eval_experiment(interval) TO ragz_app;
GRANT EXECUTE ON FUNCTION claim_due_eval_gates(integer) TO ragz_app;
