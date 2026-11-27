# Contributing

## Workflow
1. Read `CLAUDE.md` (project rules) and `IMPLEMENTATION_STATUS.md`.
2. Create a branch: `feat/<area>-<short-name>` or `fix/...`.
3. Keep changes focused on one milestone. Don't modify unrelated modules.
4. Run the quality gates for every component you touched (below). CI runs all of them.
5. Update `CHANGELOG.md`, `IMPLEMENTATION_STATUS.md` and `TEST_RESULTS.md` with **measured** results only.

## Quality gates
| Component | Commands |
|---|---|
| web | `npm run lint && npm run typecheck && npm test && npm run build && npm run test:e2e` |
| api-gateway | `mvn verify` (+ `RAGZ_IT_DB_JDBC_URL=...` for DB integration) |
| ai-engine | `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest --cov` |
| database | `scripts/validate-migrations.sh` |
| tutorials | `cd tutorials && pytest` |

## Database migrations
- Add a new file: `database/migrations/V<next>__<description>.sql`. Never edit an applied migration.
- Every tenant-owned table needs `organization_id` and the forced RLS policy (see V1).
- Add behavioural checks to `database/tests/checks.sql`.

## Commits
Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
