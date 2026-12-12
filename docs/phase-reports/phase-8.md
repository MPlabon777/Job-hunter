# Phase 8 report: testing, hardening and deployment

## What was implemented

| Part | File | What it does |
|---|---|---|
| Authentication boundary test | `backend/tests/integration/test_security_boundaries.py` | Reads every route from the OpenAPI schema (72 operations) and calls each one without a token. All return 401, except register, login, refresh and logout. A forged token is refused too. New routes are covered automatically. |
| Cross-user isolation test | same | One user creates a full set of data: resume, facts, an application with tailored documents, notifications, agent runs and search runs. A second user then calls **every** route that takes an ID of the first user's data (24 operations: reads, decisions, edits, deletes, downloads, submission actions). Each returns 403 or 404. The second user's lists are empty, and nothing of the first user's changed. |
| Concurrency tests | same | Four simultaneous "prepare application" calls for one job give one application. Four simultaneous, conflicting document decisions (approve and reject) give exactly one decision; the rest get 409 or are refused. |
| Live Redis tests | same | Run when a Redis server is reachable (CI now starts one). Two API replicas share login-throttle counters through Redis. The worker heartbeat round-trips, and the health endpoint reports the worker as running. |
| CI | `.github/workflows/ci.yml` | The backend job now has a Redis service, so the Redis tests run in CI. A new **e2e** job runs the whole stack in one runner (PostgreSQL, migrations, API, mock ATS, the production dashboard build) and drives the browser smoke test end to end: register, resume, search, prepare, approve, assisted submission to the mock ATS, automation settings, health, export, account deletion. Secrets for that job are generated randomly per run. |
| Deployment guide | `docs/deployment.md` | Services and how many of each; database roles and why the app role must not own the schema; every setting and secret; key rotation; image builds; the release and rollback procedure; recovery behaviour; the checklist before live submission may be turned on; and monitoring, backups, user-data requests and the emergency stop. |

## Checks performed

| Check | Result |
|---|---|
| Backend `pytest` with a local Redis | **128 passed** (6 new in this phase) |
| `ruff` (app, tests, alembic, mock_sites, e2e) and `mypy app` | clean |
| Browser smoke test against the local stack | passed |
| **Live Celery run**: real worker and beat on Redis, against the e2e database | Heartbeat written every 10 s. The recovery sweep fanned out to 13 users and all succeeded. A `discover_for_user` task sent through the broker auto-prepared exactly 2 applications (the configured maximum) for a user in assisted mode, and both stopped at document approval. |
| Backend Docker image (`INSTALL_BROWSER=0`) | Built. The container served `/health` against PostgreSQL, refused `/api/v1/system/health` without a token, and runs as uid 10001. |
| Backend Docker image with Chromium | Not built here: this environment blocks `cdn.playwright.dev`. CI installs Chromium the same way and runs the browser tests. |

## Testing requirements from the specification

| Requirement | Where it is tested |
|---|---|
| Job discovery accuracy, deduplication | `test_discovery.py`, `test_sources.py` (Phase 3) |
| Job matching | `test_agents.py`, `test_agents_unit.py` (Phase 4) |
| Resume and cover letter accuracy (no invented facts) | `test_agents.py` truthfulness tests (Phase 4) |
| Form field mapping | `test_mapping.py`, browser tests (Phase 6) |
| Application approval | browser tests for assisted mode, expired approval and changed answers (Phases 6–7) |
| Duplicate submission prevention | concurrent submit test (Phase 6), concurrent prepare and decision tests (Phase 8) |
| Browser failure recovery | browser failure, crash after click, lost response, and recovery sweep tests (Phases 6–7) |
| Agent communication and workflow state persistence | orchestrator tests with PostgreSQL checkpoints (Phase 4) |
| User data isolation | RLS tests (Phase 2), every-route cross-user test (Phase 8) |
| API authentication | auth tests (Phase 2), every-route 401 test (Phase 8), login throttling (Phase 7) |
| Pause and stop controls | pause tests in orchestrator and browser suites (Phases 4, 6, 7) |

## Known limitations

- Live submission to real employers is **off** and untested by design. The Greenhouse
  adapter has never run against live Greenhouse. `docs/deployment.md` §6 lists what must
  happen before it is turned on.
- The OpenAI path was tested with a fake provider only. No API key was available, and the
  default model name `gpt-6.2-sol` must be checked against the account.
- Email was tested with a fake SMTP server only.
- Dashboard-triggered pipeline runs execute inside the API request. Scheduled and
  autonomous work runs in Celery.
- The new CI e2e job is written but has not run yet. It runs on this pull request.

## How to run

See README and `docs/deployment.md`. Locally: `docker compose up --build`. Tests: `cd
backend && uv run pytest`. The Redis tests run when `REDIS_URL` points at a live server.
