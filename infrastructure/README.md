# infrastructure

- `postgres/init/01-app-role.sh`: runs on first start of an empty Postgres volume and creates the
  least-privilege `ragz_app` login role (password from `RAGZ_DB_APP_PASSWORD`). Services connect as this
  role. Only migrations run as the owner/superuser. See `database/migrations/V3__application_role.sql`.

Planned: Kubernetes manifests, Grafana dashboards, Prometheus config (v0.19).
