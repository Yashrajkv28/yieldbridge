#!/bin/sh
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  --set=app_password="$YB_APP_PASSWORD" --set=truth_password="$YB_TRUTH_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE yb_app LOGIN PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'yb_app') \gexec
SELECT format('CREATE ROLE yb_truth LOGIN PASSWORD %L', :'truth_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'yb_truth') \gexec

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO yb_app;
GRANT USAGE ON SCHEMA public TO yb_truth;
CREATE SCHEMA IF NOT EXISTS private AUTHORIZATION yb_truth;
REVOKE ALL ON SCHEMA private FROM PUBLIC;
REVOKE ALL ON SCHEMA private FROM yb_app;
GRANT USAGE, CREATE ON SCHEMA private TO yb_truth;
SQL
