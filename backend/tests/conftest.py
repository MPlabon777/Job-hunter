"""Test setup: a real PostgreSQL database, migrated once, truncated between tests.

The API connects as the non-owner app role, exactly as in production, so row-level
security is exercised by every integration test.
"""

import os
import tempfile
from collections.abc import AsyncIterator
from typing import Any

from cryptography.fernet import Fernet

os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://jobhunter_app:jobhunter_app@localhost:5432/jobhunter_test"
)
os.environ.setdefault(
    "MIGRATION_DATABASE_URL",
    "postgresql+psycopg://jobhunter:jobhunter@localhost:5432/jobhunter_test",
)
os.environ["ENV"] = "test"
os.environ.setdefault("JWT_SECRET", "test-secret-" + "x" * 40)
os.environ.setdefault("ENCRYPTION_KEYS", Fernet.generate_key().decode())
os.environ["STORAGE_BACKEND"] = "local"
os.environ["STORAGE_LOCAL_PATH"] = tempfile.mkdtemp(prefix="jobhunter-test-")
os.environ["COOKIE_SECURE"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["ENABLED_SOURCES"] = "mock"
os.environ["CELERY_EAGER"] = "true"
os.environ["MOCK_ATS_BASE_URL"] = "http://mock-ats.test"
os.environ["OPENAI_API_KEY"] = ""  # agents must work without an LLM; tests inject fakes
os.environ.setdefault("CHECKPOINT_BACKEND", "postgres")
os.environ["RATE_LIMIT_BACKEND"] = "memory"
os.environ.pop("SMTP_HOST", None)
# Use an installed Chrome when Playwright's own Chromium is not downloaded.
if os.path.exists("/usr/bin/google-chrome"):
    os.environ.setdefault("BROWSER_EXECUTABLE_PATH", "/usr/bin/google-chrome")

import httpx  # noqa: E402
import psycopg  # noqa: E402
import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402

from alembic import command  # noqa: E402
from app.db.base import Base  # noqa: E402

OWNER_DSN = os.environ["MIGRATION_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
APP_DSN = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    cfg.set_main_option("sqlalchemy.url", os.environ["MIGRATION_DATABASE_URL"])
    # Leftover rows from an interrupted run would block the downgrade's reference-data delete.
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
        existing = [r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
            "AND tablename NOT IN ('alembic_version', 'job_sources')")]
        if existing:
            conn.execute(f"TRUNCATE {', '.join(existing)} CASCADE")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    import asyncio

    from app.agents.orchestrator.checkpoint import setup

    asyncio.run(setup(os.environ["MIGRATION_DATABASE_URL"]))


@pytest.fixture(autouse=True)
def clean_tables() -> None:
    # job_sources holds reference rows seeded by the migrations.
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables if t.name != "job_sources")
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {tables} CASCADE")
        conn.execute("TRUNCATE checkpoints, checkpoint_writes, checkpoint_blobs")


@pytest.fixture(autouse=True)
def reset_overrides() -> Any:
    from app.core.ratelimit import reset_login_limiter
    from app.main import app

    reset_login_limiter()
    yield
    app.dependency_overrides.clear()


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def register_and_login(
    client: httpx.AsyncClient, email: str = "jane@example.com", password: str = "correct horse battery"
) -> dict[str, Any]:
    r = await client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    return {
        "headers": {"Authorization": f"Bearer {token}"},
        "user_id": (await client.get("/api/v1/auth/me",
                                     headers={"Authorization": f"Bearer {token}"})).json()["id"],
        "refresh": r.cookies.get("jh_refresh"),
    }


@pytest.fixture
def owner_conn() -> Any:
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
        yield conn


def act_as(conn: Any, user_id: str) -> None:
    """Row-level security binds the owner role too: let this connection see one user's rows."""
    conn.execute("SELECT set_config('app.user_id', %s, false)", (user_id,))


@pytest.fixture
def app_conn() -> Any:
    with psycopg.connect(APP_DSN, autocommit=True) as conn:
        yield conn
