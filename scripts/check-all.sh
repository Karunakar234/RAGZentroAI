#!/usr/bin/env bash
# Run every local quality gate. Usage: scripts/check-all.sh   (needs Postgres+pgvector for DB checks)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DB="${DATABASE_URL:-postgres://postgres:postgres@localhost:5432/postgres}"

echo "== database";    DATABASE_URL="$DB" "$ROOT/scripts/validate-migrations.sh"
echo "== ai-engine";   (cd "$ROOT/services/ai-engine" && uv sync --frozen -q && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest --cov)
echo "== web";         (cd "$ROOT/apps/web" && npm ci --no-audit --no-fund && npm run lint && npm run typecheck && npm test && npm run build)
echo "== api-gateway"; (cd "$ROOT/services/api-gateway" && mvn -B -q verify)
echo "== tutorials";   (cd "$ROOT/tutorials" && python -m pytest -q)
echo "✅ all checks passed"
