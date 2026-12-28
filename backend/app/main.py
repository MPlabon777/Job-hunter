"""FastAPI application factory."""

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.v1 import (
    account,
    answers,
    applications,
    auth,
    documents,
    easy_apply,
    extension,
    interviews,
    jobs,
    market,
    notifications,
    preferences,
    profile,
    resumes,
    system,
)
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.db.session import get_sessionmaker


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(
        title="Job-Hunter API",
        version="0.2.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    install_error_handlers(app)

    v1 = APIRouter(prefix="/api/v1")
    for module in (auth, profile, answers, preferences, resumes, jobs, documents, applications,
                   notifications, system, account, extension, easy_apply,
                   interviews, market):
        v1.include_router(module.router)
    app.include_router(v1)

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        async with get_sessionmaker()() as session:
            await session.execute(text("SELECT 1"))
        return {"status": "ok", "database": "ok"}

    return app


app = create_app()
