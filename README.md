# Job-Hunter

Multi-agent AI job search and application platform. A central LangGraph orchestrator
coordinates search, filtering, research, resume, cover letter, application, tracking and
notification agents. The user stays in control: live submission is off by default, and
every submission needs the user's authorization.

See [docs/architecture.md](docs/architecture.md) and [docs/phase-reports](docs/phase-reports).

## Run it (Docker)

```bash
cp .env.example .env
# Fill in JWT_SECRET and ENCRYPTION_KEYS (generation commands are in the file).
docker compose up --build
```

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

## Repository layout

```
backend/        FastAPI app, agents, workers, Alembic migrations, tests
infra/          database bootstrap scripts
docs/           architecture notes and phase reports
```
