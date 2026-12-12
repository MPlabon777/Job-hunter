# Phase 7 report: full automation, recovery, notifications

## What was implemented

| Part | Module | What it does |
|---|---|---|
| Automation policy | `alembic/versions/20261212_0003_*`, `app/api/v1/preferences.py` | Three new settings, all **off by default**. `auto_prepare_applications` lets scheduled runs prepare applications (assisted or autonomous mode only). `auto_approve_documents` approves generated documents without asking; it works only in autonomous mode and needs the password to turn on. `max_auto_prepare_per_run` caps each run. Turning anything off never needs the password. Leaving autonomous mode clears auto-approval. |
| Orchestrator | `app/agents/orchestrator/graph.py` | `document_approval` skips the interrupt only when the policy above is on and automation is not paused. It records the actor `auto_policy` in the history and audit log, and sends no "approval needed" notification. Every other path still stops for the user. |
| Auto-prepare | `app/agents/orchestrator/auto_prepare.py`, `app/workers/tasks.py` | After each **scheduled** discovery: the best-scoring active jobs at or above the minimum score, with no application yet and not dismissed, capped by the per-run maximum and by what is left of the daily limit. One `prepare_application` task per job. The application lock and the unique (user, job) row prevent duplicates. |
| Tracking agent | `app/agents/tracking/agent.py` | Recovery sweep for each user, run by the beat schedule every 5 minutes. It does these safe, idempotent repairs: (1) a SUBMITTING record whose worker died becomes **SUBMISSION_UNCERTAIN**, never "not submitted"; (2) uncertain submissions are checked with the ATS after the grace period; (3) expired approvals are expired, and an expired submission approval returns the application to READY_TO_SUBMIT, so a stale preview cannot be used; (4) dead locks are released; (5) runs stuck in RUNNING are marked FAILED; (6) unsubmitted applications for closed postings are closed; (7) one follow-up reminder is sent after 14 quiet days. Each sweep is itself a recorded agent run. |
| Notification agent | `app/services/notifications.py`, `app/services/email.py` | Optional SMTP email, sent only for the notification types the user picks. A notification is marked sent only after the server accepts it, so failures are retried and nothing is sent twice. Daily or weekly digests (counts only). Email text matches the in-app text: titles, counts and links, never resume content or answers. |
| Health | `app/services/health.py`, `GET /api/v1/system/health` | Status of the database and Redis, the worker heartbeat (written to Redis every 60 s by a beat task), and per-agent statistics: last success, last failure, 24 h successes and failures, and how many are running. An agent is marked failing when at least half of its last 24 h of runs failed. |
| Login throttling | `app/core/ratelimit.py` | After 5 failed logins for an account within 15 minutes, the API returns 429 with a Retry-After header (one IP gets 4× that allowance). A successful login resets the account's counter. The counters live in Redis, falling back to process memory if Redis is down. Each refusal is audited (`auth.login_throttled`). |
| Account data | `app/services/account.py`, `GET /account/export`, `DELETE /account` | Export is one JSON file with every row about the user, decrypted, without password or token hashes or embeddings. Delete needs the password and the word `DELETE`. It removes all of the user's rows, including the append-only history (the trigger now allows a delete only within a transaction that sets `app.purge_user` to that user's id), then the stored files and workflow checkpoints, and leaves one anonymous `account.deleted` audit event. |
| Beat schedule | `app/workers/celery_app.py` | discovery (45 min), recovery sweep (5 min), email delivery (2 min), daily digest (08:00 UTC), weekly digest (Mondays), worker heartbeat (60 s). |
| Dashboard | `frontend/src/app/(app)/…` | Automation page: auto-prepare, maximum per run, and auto-approve (asks for the password). Preferences page: digest frequency, email opt-in and email types. Agent activity page: a system health card. Profile page: "Download my data" and "Delete account". |

## Architecture decisions

- **Recovery never guesses.** An interrupted submission is "uncertain" until the ATS or the user settles it. The sweep checks a row's state and lock before every change, so it is safe to run alongside the orchestrator.
- **Auto-approval is a policy read inside the graph, not a separate agent.** That keeps one writer per application and puts each automatic decision in the same history and audit trail as a manual one.
- **Pipeline calls from the dashboard still run inside the API request.** Scheduled work (discovery, auto-prepare, autonomous submission, sweeps, email) runs in Celery workers. Moving the interactive endpoints onto the queue would need the dashboard to poll; that is listed as a remaining task rather than done halfway.

## Tests performed

- Backend `pytest`: **122 passed**, 21 of them new. `ruff` (app, tests, alembic, mock_sites, e2e) and `mypy` are clean.
  - `tests/integration/test_automation.py` (12): automation-policy password rules; auto-prepare opt-in, mode, dismissed jobs, existing applications, daily limit and pause; the real Celery discovery task auto-preparing in a worker thread; tracking closing applications for closed jobs; stuck runs and dead locks; a single follow-up reminder; email opt-in, retry after failure and no double send; digest counts and settings; the health endpoint; login throttling and its audit event; export contents with no secrets; account deletion of that user's data only, with files removed and other users' history still append-only.
  - `tests/integration/test_application_agent.py` (5 new browser tests against the mock ATS): autonomous mode plus auto-approval applies with no user step and records `auto_policy`; a paused account does nothing; a crashed submission is re-offered by the sweep only after the grace period and only when the ATS has no record; a worker that died after the click becomes uncertain, is not resubmitted, and is confirmed as applied by the sweep's ATS check; an expired submission approval cannot be used.
  - `tests/unit/test_notifications_and_limits.py` (4): SMTP sender with TLS and login (fake SMTP server), disabled sender, limiter thresholds, and the fallback to memory.
- Frontend: `tsc` clean, `vitest` 10 passed, `next build` succeeded.
- Browser smoke test (`e2e/dashboard_smoke.py`) against a local stack **passed**. Beyond the earlier steps it now turns on auto-prepare, checks the health card, downloads the export, deletes the account and confirms that login is refused.

## Known limitations

- Email was tested against a fake SMTP server only, not a real mail provider.
- Redis was not running in this environment, so the Redis paths (shared login counters, heartbeat) ran only through their fallbacks. The health endpoint correctly reported Redis as unavailable. The Redis code is straightforward but was not exercised against a live server.
- The worker heartbeat and beat schedule were not run in a live Celery process here (the tests run tasks inline). The Docker images were not rebuilt in this phase.
- Interactive pipeline endpoints still run in the API process (see above).
- Live submission to real employers remains **off**, and nothing was tested against a real employer.

## Remaining tasks (Phase 8)

Concurrency and authorization hardening tests, browser tests in CI, and deployment documentation.

## How to run

As in earlier phases (see README). New optional settings are in `.env.example`: `SMTP_*`, `APP_BASE_URL`, `RECOVERY_INTERVAL_MINUTES`, `WORKER_HEARTBEAT_SECONDS`, `LOGIN_MAX_FAILURES`, `LOGIN_WINDOW_MINUTES` and `RATE_LIMIT_BACKEND`. Run `alembic upgrade head` to apply migration 0003.
