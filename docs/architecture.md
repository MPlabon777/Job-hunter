# Architecture

The full Phase 1 design (architecture diagram, schema, API plan, orchestration flow,
source and ATS choices, risks) lives in the project's plan document. This file records
the decisions that shape the code.

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Backend | FastAPI, SQLAlchemy 2 async, Alembic | Typed, async, matches the spec |
| Database | PostgreSQL 16 + pgvector, row-level security | One store for records, embeddings and isolation |
| Isolation | App connects as `jobhunter_app` (not the owner); every user table has an RLS policy on `app.user_id`, set per transaction | A missed `WHERE user_id = ...` cannot leak data |
| IDs | UUIDv7 | Time-ordered, safe to expose |
| Auth | Argon2id passwords, 15-minute JWT access tokens, rotating opaque refresh tokens in an httpOnly cookie, reuse detection revokes the family | Standard, revocable |
| PII at rest | Fernet field encryption (phone, contact email, answers); local files encrypted; S3 uses SSE | Spec 13.4 |
| Truthfulness | Resume parsed into `profile_facts`, each with its source text; only `verified` facts may feed generators | Spec 3.5 non-negotiables |
| Automation default | `research_only`; autonomous needs the password again; every change audited | Spec 5 and 13.2 |
| Audit | `audit_events` and `application_events` are append-only (database trigger) | Spec 11 |
| Job sources | Greenhouse and Lever public job-board APIs, Adzuna API; Indeed/LinkedIn unsupported (no permitted API) | Spec 3.2 constraints |
| First ATS | Greenhouse hosted application form via Playwright | Employer API keys are not available to candidates |
| Object storage | Local encrypted volume in development, S3 in production | The MinIO community image is no longer published on Docker Hub |

## Layers

```
api/v1 (HTTP, auth, validation) -> services (business rules, no HTTP) -> db/models
documents/ (readers + deterministic parser)    core/ (config, security, crypto, logging)
```

Agents (Phase 4) call services, never the HTTP layer, so policy checks apply to every caller.
