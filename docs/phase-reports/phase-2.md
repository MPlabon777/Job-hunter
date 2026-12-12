# Phase 2 report: backend foundation

## What was implemented
- FastAPI app factory, typed settings, structured JSON logging with redaction, error mapping.
- All 24 tables (the spec's 21 plus `profile_facts`, `user_job_states`, `refresh_tokens`) with one Alembic migration.
- Row-level security on the 18 user-owned tables; append-only triggers on `audit_events` and `application_events`.
- Auth: register, login, refresh with rotation and reuse detection, logout, `/auth/me`.
- Profile (encrypted phone and contact email), preferences with validated score weights, verified answers.
- Automation settings: default research-only, autonomous needs password re-entry, pause and resume, all audited.
- Resume upload (type sniffed from bytes, 10 MB limit, SHA-256), encrypted local storage or S3, download, delete.
- Deterministic resume parser (DOCX, PDF, text) into facts with source text; review, correct, reject, verify-all.
- Docker Compose (Postgres with pgvector, Redis, migrate job, API) and GitHub Actions CI.

## Tests
44 tests (unit and integration against real PostgreSQL as the non-owner role): all pass.
`ruff` and `mypy` clean. The Compose stack was built and smoke-tested: health, register,
login, uploading the real resume and parsing it (89 facts, 0 unparsed lines).

## Known limitations
- No login rate limiting yet (planned with Redis in Phase 7).
- Parser is rule-based; unusual layouts may leave lines unparsed (reported in the parse summary). LLM-assisted parsing arrives in Phase 4.
- Account export and deletion endpoints are planned for Phase 7.
