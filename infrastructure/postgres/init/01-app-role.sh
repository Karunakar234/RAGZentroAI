#!/bin/bash
# Runs once, on first start of an EMPTY data volume (docker-entrypoint-initdb.d).
# Creates the least-privilege login role the services use. Grants come from migration V3.
# The superuser POSTGRES_USER bypasses row-level security, so services must never connect as it.
set -euo pipefail
: "${RAGZ_DB_APP_PASSWORD:?RAGZ_DB_APP_PASSWORD must be set}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app_password="$RAGZ_DB_APP_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE ragz_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ragz_app') \gexec
SELECT format('ALTER ROLE ragz_app LOGIN PASSWORD %L', :'app_password') \gexec
SQL
