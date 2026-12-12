#!/usr/bin/env bash
# Creates the jobhunter_test database used by the backend test suite.
# Usage (Docker): docker compose exec -T postgres bash < infra/postgres/create-test-db.sh
set -euo pipefail
psql -v ON_ERROR_STOP=1 -U postgres <<'SQL'
SELECT 'CREATE DATABASE jobhunter_test OWNER jobhunter'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'jobhunter_test')\gexec
\connect jobhunter_test
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS vector;
GRANT USAGE ON SCHEMA public TO jobhunter_app;
ALTER DEFAULT PRIVILEGES FOR ROLE jobhunter IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO jobhunter_app;
SQL
