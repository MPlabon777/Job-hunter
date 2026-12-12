-- Runs once when the Postgres container's data volume is first created.
-- jobhunter      owns the schema and runs migrations.
-- jobhunter_app  is what the API and workers use; it is not the owner, so row-level
--                security policies apply to it.
-- Passwords here are for local development only; production uses a secrets manager.
CREATE ROLE jobhunter LOGIN PASSWORD 'jobhunter';
CREATE ROLE jobhunter_app LOGIN PASSWORD 'jobhunter_app';
CREATE DATABASE jobhunter OWNER jobhunter;
\connect jobhunter
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS vector;
GRANT USAGE ON SCHEMA public TO jobhunter_app;
ALTER DEFAULT PRIVILEGES FOR ROLE jobhunter IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO jobhunter_app;
ALTER DEFAULT PRIVILEGES FOR ROLE jobhunter IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO jobhunter_app;
