"""Background tasks. Each is idempotent and safe to retry."""

import asyncio
import uuid

from sqlalchemy import select

from app.core.logging import get_logger
from app.db.models import User
from app.services.discovery import run_discovery
from app.sources.registry import build_adapters
from app.workers.celery_app import celery_app
from app.workers.db import worker_session

log = get_logger(__name__)


async def _discover(user_id: str, trigger: str) -> dict[str, object]:
    async with worker_session() as session:
        summary = await run_discovery(session, uuid.UUID(user_id), build_adapters(),
                                      trigger=trigger)
        await session.commit()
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
