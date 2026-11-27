#!/usr/bin/env bash
# Apply every migration in database/migrations to a FRESH database, then run
# behavioural checks (pgvector, full-text, RLS tenant isolation, constraints).
#
# Usage: DATABASE_URL=postgres://user:pass@localhost:5432/postgres scripts/validate-migrations.sh
# The script creates and drops a temporary database `ragz_migration_check`.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ADMIN_URL="${DATABASE_URL:-postgres://postgres:postgres@localhost:5432/postgres}"
DB="ragz_migration_check"
CHECK_URL="${ADMIN_URL%/*}/$DB"

psql "$ADMIN_URL" -v ON_ERROR_STOP=1 -q -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB"
trap 'psql "$ADMIN_URL" -q -c "DROP DATABASE IF EXISTS $DB" >/dev/null 2>&1 || true' EXIT

for f in $(ls "$ROOT"/database/migrations/V*__*.sql | sort -V); do
  echo "→ applying $(basename "$f")"
  psql "$CHECK_URL" -v ON_ERROR_STOP=1 -q -f "$f"
done

echo "→ running behavioural checks"
psql "$CHECK_URL" -v ON_ERROR_STOP=1 -q -f "$ROOT/database/tests/checks.sql"
echo "✅ migrations valid"
