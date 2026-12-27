# Job-Hunter

Multi-agent AI job search and application platform. A central LangGraph orchestrator
coordinates search, filtering, research, resume, cover letter, application, tracking and
notification agents. The user stays in control: live submission is off by default, and
every submission needs the user's authorization.

The quickest way to use it is **Easy apply**: pick jobs, tap Apply, check each filled form, tap
Send. It works on a phone; see [docs/easy-apply.md](docs/easy-apply.md).
Interviews, interview preparation, a resume score and pay pages are in
[docs/career-tools.md](docs/career-tools.md).

See [docs/architecture.md](docs/architecture.md), [docs/deployment.md](docs/deployment.md) and [docs/phase-reports](docs/phase-reports).
To run it on its own every day (recent jobs, 10 applications a day, no repeats), see [docs/daily-autopilot.md](docs/daily-autopilot.md).

## Run it (Docker)

```bash
cp .env.example .env        # PowerShell: Copy-Item .env.example .env
# Fill in JWT_SECRET and ENCRYPTION_KEYS (generation commands, for bash and PowerShell,
# are in the file). The server refuses to start while they are still "change-me".
docker compose up --build
```

Every service restarts on its own after a reboot or a Docker Desktop restart, so the daily
autopilot keeps running as long as Docker does.

**First jobs.** A new account starts with an empty company watchlist, and Adzuna needs free
keys (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`), so the first search finds nothing until you add
companies under Preferences or set the keys. To try the app with fictional jobs, add `mock`
to `ENABLED_SOURCES`.

- Dashboard: http://localhost:3000 (register an account there)
- API: http://localhost:8000, interactive docs at http://localhost:8000/api/docs
- Health: http://localhost:8000/health

## Run the backend tests

```bash
docker compose up -d postgres
docker compose exec -T postgres bash < infra/postgres/create-test-db.sh
# PowerShell: Get-Content infra/postgres/create-test-db.sh | docker compose exec -T postgres bash
cd backend
uv sync
uv run playwright install chromium    # the browser automation tests need it
uv run pytest
```

Run one test suite at a time: the tests share the `jobhunter_test` database and reset it at
the start. Coverage: `uv run --with pytest-cov pytest --cov=app`.

Without Docker, any PostgreSQL 16 with pgvector works: run `infra/postgres/01-init.sql`
and `infra/postgres/create-test-db.sh` as a superuser first.

## Run the dashboard locally

```bash
cd frontend
npm ci
API_URL=http://localhost:8000 npm run dev   # proxies /api to the backend
# PowerShell: $env:API_URL="http://localhost:8000"; npm run dev
npm run typecheck && npm test               # type check and component tests
```

Browser smoke test against a running stack (mock jobs, no LLM):

```bash
cd backend && uv run python ../e2e/dashboard_smoke.py --shots /tmp/shots
# set CHROME_PATH to use an installed Chrome instead of Playwright's Chromium
```

The same way, `e2e/easy_apply_e2e.py` runs Easy apply on a phone-sized screen.

## Browser extension

`extension/` is a Chrome extension that fills job applications in your own browser from your
verified profile and attaches a tailored resume and cover letter. It never submits. See
[extension/README.md](extension/README.md) to install it.

## Repository layout

```
backend/        FastAPI app, agents, workers, Alembic migrations, tests
frontend/       Next.js dashboard
extension/      Chrome extension: autofill with tailored documents
e2e/            browser smoke tests against a running stack
infra/          database bootstrap scripts
docs/           architecture notes and phase reports
```
