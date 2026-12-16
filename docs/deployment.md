# Deploying Job-Hunter

This guide turns the local Docker Compose stack into a production deployment. The defaults
are safe: research-only mode, no live submission to real employers, and no email.

## 1. Components

| Service | Image / command | Instances | Notes |
|---|---|---|---|
| `postgres` | PostgreSQL 16 with `pgvector` and `citext` | 1 (managed service recommended) | Holds all data and the LangGraph checkpoints. Row-level security isolates users. |
| `redis` | Redis 7 | 1 | Celery broker and results, shared login-throttle counters, worker heartbeat. |
| `migrate` | backend image: `alembic upgrade head && python -m app.agents.orchestrator.checkpoint` | Runs once per release | Runs as the schema **owner** role. |
| `api` | backend image: `uvicorn app.main:app --host 0.0.0.0 --port 8000` | 2 or more | Stateless. Connects as the **non-owner** app role so RLS applies. |
| `worker` | backend image: `celery -A app.workers.celery_app worker -Q celery` | 1 or more | Runs scheduled discovery, auto-prepare, autonomous submission, sweeps and email. Needs Chromium (see §4). |
| `beat` | backend image: `celery -A app.workers.celery_app beat` | **Exactly 1** | Two beats would schedule every task twice. Tasks are idempotent, but it wastes work. |
| `web` | frontend image (Next.js standalone) | 2 or more | `API_URL` is fixed at **build** time (`--build-arg API_URL=...`). It proxies `/api` to the API. |
| `mock-ats` | backend image: `uvicorn mock_sites.ats:app` | **Do not deploy** | Test fixture only. |

Put a TLS-terminating reverse proxy or load balancer in front of `web`. Only `web` needs to
be public. Keep `api` reachable from `web` only, unless you want the API docs exposed.

## 2. Database roles

Run `infra/postgres/01-init.sql` once as a superuser, with **your own passwords** in place
of the development ones:

- `jobhunter` owns the schema and is used only by `migrate` (`MIGRATION_DATABASE_URL`).
- `jobhunter_app` is used by `api`, `worker` and `beat` (`DATABASE_URL`). It is not the
  owner, and every user-scoped table has `FORCE ROW LEVEL SECURITY`.

Never point `DATABASE_URL` at the owner role or a superuser: superusers bypass RLS.

## 3. Configuration and secrets

All settings are environment variables (see `.env.example`). Store secrets in your
platform's secrets manager, never in the image or the repository.

| Variable | Required | Notes |
|---|---|---|
| `JWT_SECRET` | yes | At least 32 random characters: `openssl rand -hex 32`. Rotating it signs everyone out. |
| `ENCRYPTION_KEYS` | yes | Comma-separated Fernet keys. The first encrypts and all decrypt. To rotate, put the new key first and keep the old one until old data has been re-saved. **Losing every key loses the encrypted fields and files.** Back the keys up separately from the database. |
| `DATABASE_URL`, `MIGRATION_DATABASE_URL` | yes | See §2. |
| `REDIS_URL` | yes | Use a password and TLS (`rediss://`) on shared networks. |
| `COOKIE_SECURE` | yes | Keep `true` in production (HTTPS only). |
| `CORS_ORIGINS` | yes | The public dashboard origin, e.g. `https://jobs.example.com`. |
| `STORAGE_BACKEND` | yes | `s3` for more than one API or worker host (`S3_*` variables). `local` needs a shared volume. Files are encrypted before upload either way. |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | optional | Without a key, agents use their deterministic paths. Check that `OPENAI_MODEL` names a model your account can use. |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | optional | Adzuna job search. Greenhouse and Lever boards need no key. |
| `ENABLED_SOURCES` | yes | e.g. `greenhouse,lever,adzuna`. Do **not** include `mock` in production. |
| `SMTP_*`, `APP_BASE_URL` | optional | Email notifications. `APP_BASE_URL` is the public dashboard URL used in email links. |
| `LIVE_SUBMISSION_ENABLED` | keep `false` | See §6. |
| `SUBMISSION_ALLOWED_HOSTS` | | Hosts the browser may open while live submission is off. In production, set it to an empty value or to your own staging ATS. |
| `RATE_LIMIT_BACKEND` | `redis` | `memory` is per process and only suits a single API instance. |

## 4. Building images

```bash
docker build -t jobhunter-api:VERSION backend                       # includes Chromium
docker build -t jobhunter-web:VERSION --build-arg API_URL=http://api:8000 frontend
```

The backend image downloads Chromium during the build (`playwright install --with-deps
chromium`, from `cdn.playwright.dev`). Both `api` and `worker` need Chromium: the API
fills the form when you press "Fill & submit" or approve a submission in the dashboard.
Only `beat` never opens a browser and can use a smaller image built with
`--build-arg INSTALL_BROWSER=0`. The image runs as an unprivileged user (uid 10001).

## 5. Release procedure

1. Back up the database (and keep the encryption keys).
2. Run `migrate` with the new image and wait for it to finish.
3. Roll out `api`, `worker` and `web`, then restart `beat`.
4. Check `GET /health` (no auth; database) and, signed in, `GET /api/v1/system/health`
   (database, Redis, worker heartbeat, per-agent failures). The **Agent activity** page
   shows the same.

Rollback: redeploy the previous images. Migrations have downgrades (`alembic downgrade -1`),
but take a backup first. A downgrade that removes columns drops their data.

Workers use `acks_late`: a task lost when a worker stops is redelivered. Paused workflows
live in PostgreSQL checkpoints and resume on any instance. Within 5 minutes the tracking
agent's sweep repairs whatever a killed worker left behind (dead locks, unfinished runs,
interrupted submissions marked uncertain).

## 6. Turning on live submission (only with explicit authorization)

Live submission is **off** in this codebase. It has been tested only against the bundled
mock ATS. Before setting `LIVE_SUBMISSION_ENABLED=true`:

1. Get explicit written approval from the account owner and confirm that the target
   sites' terms allow automated applications.
2. Test the ATS adapters against a staging or test posting you control where you can.
   Lever, Ashby, Workable and SmartRecruiters were built from live forms' structure and the
   others from their public structure, but none has yet submitted to a live employer (see
   [daily-autopilot.md](daily-autopilot.md#supported-application-forms)).
3. Keep every user in assisted mode at first. Autonomous mode is opt-in per user, needs
   the password, and is bounded by the daily and total limits.
4. Watch the first submissions on the **Applications** page and in the audit log.

CAPTCHAs, sign-in walls and access restrictions are never bypassed. The agent stops and
asks the user instead.

## 7. Operations

- **Logs** are structured JSON on stdout, with resumes, answers, tokens and passwords
  redacted. Ship them to your log platform.
- **Monitoring**: alert when `/health` fails, when the worker heartbeat goes stale (the
  `/system/health` `worker` field), and when agents show `failing`.
- **Backups**: daily PostgreSQL backups with point-in-time recovery. Back up the
  object-store bucket and the encryption keys too.
- **User data**: users can export their data (`GET /api/v1/account/export`) and delete
  their account (`DELETE /api/v1/account`) from the Profile page. Deletion removes their
  rows, files and workflow checkpoints, and leaves one anonymous audit event.
- **Emergency stop**: each user's **Pause all automation** stops scheduled runs and halts
  workflows at their next step. To stop everything at once, scale `worker` and `beat` to
  zero. The API keeps serving the dashboard.
