"""Background tasks. Each is idempotent and safe to retry."""

import asyncio
import uuid

from sqlalchemy import select

from app.agents.orchestrator import auto_prepare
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
        result = summary.model_dump(mode="json")
        if trigger == "scheduled":
            jobs = await auto_prepare.candidates(session, uuid.UUID(user_id))
            result["auto_prepare"] = [str(j) for j in jobs]
        return result


@celery_app.task(name="app.workers.tasks.discover_for_user", bind=True, max_retries=2,
                 default_retry_delay=120)
def discover_for_user(self, user_id: str, trigger: str = "scheduled") -> dict[str, object]:  # type: ignore[no-untyped-def]
    try:
        result = asyncio.run(_discover(user_id, trigger))
    except Exception as exc:
        log.warning("task.discover_failed", user_id=user_id, error=type(exc).__name__)
        raise self.retry(exc=exc) from exc
    # Auto-prepare (opt-in): one orchestrator task per selected job. Each task takes the
    # application's lock, so a duplicate dispatch cannot create a second application.
    for job_id in result.get("auto_prepare", []):  # type: ignore[attr-defined]
        prepare_application.delay(user_id, job_id)
    return result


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


async def _prepare(user_id: str, job_id: str, use_llm: bool, force: bool,
                   easy_apply: bool = False) -> dict[str, object]:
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
            if easy_apply:
                result = await orchestrator.easy_apply(deps, saver, uuid.UUID(user_id),
                                                       uuid.UUID(job_id))
            else:
                result = await orchestrator.start(deps, saver, uuid.UUID(user_id),
                                                  uuid.UUID(job_id), use_llm=use_llm,
                                                  force=force)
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


@celery_app.task(name="app.workers.tasks.easy_apply", bind=True, max_retries=1,
                 default_retry_delay=30)
def easy_apply(self, user_id: str, job_id: str) -> dict[str, object]:  # type: ignore[no-untyped-def]
    """The user pressed Apply: tailor the documents and fill the form in one go."""
    try:
        return asyncio.run(_prepare(user_id, job_id, use_llm=True, force=True, easy_apply=True))
    except Exception as exc:
        log.warning("task.easy_apply_failed", user_id=user_id, error=type(exc).__name__)
        raise self.retry(exc=exc) from exc


async def _resume_submission(user_id: str, application_id: str,
                             approved_hash: str | None = None) -> dict[str, object]:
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
            if approved_hash is None:
                result = await orchestrator.start_submission(deps, saver, uuid.UUID(user_id),
                                                             uuid.UUID(application_id))
            else:
                result = await orchestrator.decide_submission(
                    deps, saver, uuid.UUID(user_id), uuid.UUID(application_id), approved=True,
                    expected_hash=approved_hash)
        return {"application_id": result["application_id"], "status": result["status"]}
    finally:
        await engine.dispose()


@celery_app.task(name="app.workers.tasks.resume_submission", bind=True, max_retries=1,
                 default_retry_delay=60)
def resume_submission(self, user_id: str, application_id: str) -> dict[str, object]:  # type: ignore[no-untyped-def]
    """Fill the form again for an application whose questions the user has now answered:
    assisted mode then asks for approval, autonomous mode submits within the limits."""
    try:
        return asyncio.run(_resume_submission(user_id, application_id))
    except Exception as exc:
        log.warning("task.resume_failed", user_id=user_id, error=type(exc).__name__)
        raise self.retry(exc=exc) from exc


@celery_app.task(name="app.workers.tasks.send_application")
def send_application(user_id: str, application_id: str, approved_hash: str) -> dict[str, object]:
    """Submit the exact form the user approved. Not retried here: the orchestrator records an
    unclear result as unconfirmed, and a second attempt must be the user's decision."""
    return asyncio.run(_resume_submission(user_id, application_id, approved_hash))


# --- recovery, notifications, health --------------------------------------------------------

async def _sweep(user_id: str) -> dict[str, object]:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from app.agents.application.agent import ApplyDeps
    from app.agents.tracking import agent as tracking_agent
    from app.core.config import get_settings
    from app.services.storage import get_storage

    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    try:
        deps = ApplyDeps(sessionmaker=async_sessionmaker(engine, expire_on_commit=False),
                         storage=get_storage())
        report = await tracking_agent.sweep(deps, uuid.UUID(user_id))
        return report.model_dump(mode="json")
    finally:
        await engine.dispose()


@celery_app.task(name="app.workers.tasks.recovery_sweep_for_user", bind=True, max_retries=2,
                 default_retry_delay=60)
def recovery_sweep_for_user(self, user_id: str) -> dict[str, object]:  # type: ignore[no-untyped-def]
    try:
        return asyncio.run(_sweep(user_id))
    except Exception as exc:
        log.warning("task.sweep_failed", user_id=user_id, error=type(exc).__name__)
        raise self.retry(exc=exc) from exc


@celery_app.task(name="app.workers.tasks.schedule_recovery")
def schedule_recovery() -> int:
    """Tracking agent sweep for every active user (paused users too: recovery is not
    automation, it only makes state truthful)."""
    user_ids = asyncio.run(_active_user_ids())
    for user_id in user_ids:
        recovery_sweep_for_user.delay(user_id)
    return len(user_ids)


async def _deliver(user_id: str) -> int:
    from app.services.email import get_email_sender
    from app.services.notifications import deliver_email, deliver_push
    from app.services.push import get_push_sender

    sent = 0
    sender = get_email_sender()
    if sender.enabled:
        async with worker_session() as session:
            sent += await deliver_email(session, uuid.UUID(user_id), sender)
    async with worker_session() as session:
        sent += await deliver_push(session, uuid.UUID(user_id), get_push_sender())
    return sent


@celery_app.task(name="app.workers.tasks.deliver_notifications")
def deliver_notifications() -> int:
    """Email (when SMTP is set) and phone push (for users with an ntfy topic)."""
    return sum(asyncio.run(_deliver(u)) for u in asyncio.run(_active_user_ids()))


async def _remind(user_id: str) -> int:
    from app.services.interviews import remind

    async with worker_session() as session:
        return len(await remind(session, uuid.UUID(user_id)))


@celery_app.task(name="app.workers.tasks.remind_interviews")
def remind_interviews() -> int:
    """A notification the day before each interview; delivery picks it up like any other."""
    return sum(asyncio.run(_remind(u)) for u in asyncio.run(_active_user_ids()))


async def _digest(user_id: str, period: str) -> bool:
    from app.services.notifications import send_digest

    async with worker_session() as session:
        return await send_digest(session, uuid.UUID(user_id), period) is not None  # type: ignore[arg-type]


@celery_app.task(name="app.workers.tasks.send_digests")
def send_digests(period: str = "daily") -> int:
    return sum(1 for u in asyncio.run(_active_user_ids()) if asyncio.run(_digest(u, period)))


@celery_app.task(name="app.workers.tasks.heartbeat")
def heartbeat() -> bool:
    from app.services.health import write_heartbeat

    asyncio.run(write_heartbeat())
    return True
