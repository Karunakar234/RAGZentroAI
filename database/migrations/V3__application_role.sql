-- RAGZentro AI · V3: least-privilege application role
--
-- WHY: PostgreSQL superusers (and roles with BYPASSRLS) ignore row-level security, even with
-- FORCE ROW LEVEL SECURITY. The official postgres Docker image makes POSTGRES_USER a superuser,
-- so services must NOT connect as it. Migrations run as the owner; services connect as
-- `ragz_app`, which can read/write data but cannot bypass RLS or change the schema.
--
-- The role is created NOLOGIN here. Deployment gives it a password and LOGIN, e.g. the Docker
-- init script infrastructure/postgres/init/01-app-role.sh, or manually:
--   ALTER ROLE ragz_app LOGIN PASSWORD '<secret>';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ragz_app') THEN
        CREATE ROLE ragz_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END $$;

-- Defensive: if the role pre-existed with dangerous attributes, strip them.
ALTER ROLE ragz_app NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;

GRANT USAGE ON SCHEMA public TO ragz_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO ragz_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO ragz_app;
-- The migration history is the owner's business only (table exists when Flyway applies this).
DO $$
BEGIN
    IF to_regclass('public.flyway_schema_history') IS NOT NULL THEN
        REVOKE ALL ON TABLE flyway_schema_history FROM ragz_app;
    END IF;
END $$;

-- Tables created by future migrations (run by the same owner) are granted automatically.
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ragz_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO ragz_app;

-- Audit events are append-only for the application.
REVOKE UPDATE, DELETE ON TABLE audit_events FROM ragz_app;
