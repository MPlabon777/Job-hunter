# Job-Hunter

Multi-agent AI job search and application platform. A central LangGraph orchestrator
coordinates search, filtering, research, resume, cover letter, application, tracking and
notification agents. The user stays in control: live submission is off by default, and
every submission needs the user's authorization.

See [docs/architecture.md](docs/architecture.md), [docs/deployment.md](docs/deployment.md) and [docs/phase-reports](docs/phase-reports).
To run it on its own every day (recent jobs, 10 applications a day, no repeats), see [docs/daily-autopilot.md](docs/daily-autopilot.md).

## Run it (Docker)

```bash
cp .env.example .env
# Fill in JWT_SECRET and ENCRYPTION_KEYS (generation commands are in the file).
docker compose up --build
```

- Dashboard: http://localhost:3000 (register an account there)
- API: http://localhost:8000, interactive docs at http://localhost:8000/api/docs
- Health: http://localhost:8000/health

## Run the backend tests

```bash
docker compose up -d postgres
docker compose exec -T postgres bash < infra/postgres/create-test-db.sh
cd backend
uv sync
uv run pytest
```

Without Docker, any PostgreSQL 16 with pgvector works: run `infra/postgres/01-init.sql`
and `infra/postgres/create-test-db.sh` as a superuser first.

## Run the dashboard locally

```bash
cd frontend
npm ci
API_URL=http://localhost:8000 npm run dev   # proxies /api to the backend
npm run typecheck && npm test               # type check and component tests
```

Browser smoke test against a running stack (mock jobs, no LLM):

```bash
cd backend && uv run python ../e2e/dashboard_smoke.py --shots /tmp/shots
# set CHROME_PATH to use an installed Chrome instead of Playwright's Chromium
```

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
