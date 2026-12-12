"""Background tasks. Each is idempotent and safe to retry."""

import asyncio
import uuid

from sqlalchemy import select

from app.agents.orchestrator.discovery_flow import discover_and_score
from app.core.logging import get_logger
from app.db.models import User
from app.llm.provider import get_llm
from app.sources.registry import build_adapters
from app.workers.celery_app import celery_app
from app.workers.db import worker_session

log = get_logger(__name__)


async def _discover(user_id: str, trigger: str) -> dict[str, object]:
    async with worker_session() as session:
        summary = await discover_and_score(session, uuid.UUID(user_id), build_adapters(),
                                           get_llm(), trigger=trigger)
        return summary.model_dump(mode="json")


@celery_app.task(name="app.workers.tasks.discover_for_user", bind=True, max_retries=2,
                 default_retry_delay=120)
def discover_for_user(self, user_id: str, trigger: str = "scheduled") -> dict[str, object]:  # type: ignore[no-untyped-def]
    try:
        return asyncio.run(_discover(user_id, trigger))
    except Exception as exc:
        log.warning("task.discover_failed", user_id=user_id, error=type(exc).__name__)
        raise self.retry(exc=exc) from exc


async def _active_user_ids() -> list[str]:
    async with worker_session() as session:
        rows = await session.scalars(select(User.id).where(User.is_active.is_(True)))
        return [str(r) for r in rows]


@celery_app.task(name="app.workers.tasks.schedule_discovery")
def schedule_discovery() -> int:
    """Fan out one discovery task per active user; paused users are skipped inside the task."""
    user_ids = asyncio.run(_active_user_ids())
    for user_id in user_ids:
        discover_for_user.delay(user_id, "scheduled")
    return len(user_ids)


async def _prepare(user_id: str, job_id: str, use_llm: bool, force: bool) -> dict[str, object]:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from app.agents.orchestrator import graph as orchestrator
    from app.agents.orchestrator.checkpoint import checkpointer
    from app.core.config import get_settings
    from app.services.storage import get_storage

    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    try:
        deps = orchestrator.PipelineDeps(
            sessionmaker=async_sessionmaker(engine, expire_on_commit=False),
            llm=get_llm(), storage=get_storage())
        async with checkpointer() as saver:
            result = await orchestrator.start(deps, saver, uuid.UUID(user_id),
                                              uuid.UUID(job_id), use_llm=use_llm, force=force)
        return {"application_id": result["application_id"], "status": result["status"]}
    finally:
        await engine.dispose()


@celery_app.task(name="app.workers.tasks.prepare_application", bind=True, max_retries=1,
                 default_retry_delay=60)
def prepare_application(self, user_id: str, job_id: str, use_llm: bool = True,  # type: ignore[no-untyped-def]
                        force: bool = False) -> dict[str, object]:
    try:
        return asyncio.run(_prepare(user_id, job_id, use_llm, force))
    except Exception as exc:
        log.warning("task.prepare_failed", user_id=user_id, error=type(exc).__name__)
        raise self.retry(exc=exc) from exc
