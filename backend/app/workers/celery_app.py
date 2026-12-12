"""Celery application: Redis broker, persistent queues, beat schedule."""

from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery("jobhunter", broker=settings.redis_url, backend=settings.redis_url,
                    include=["app.workers.tasks"])
celery_app.conf.update(
    task_acks_late=True,  # a task lost with its worker is redelivered
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=15 * 60,
    task_soft_time_limit=12 * 60,
    task_always_eager=settings.celery_eager,
    timezone="UTC",
    task_routes={"app.workers.tasks.browser_*": {"queue": "browser"}},
    beat_schedule={
        "discovery-for-all-users": {
            "task": "app.workers.tasks.schedule_discovery",
            "schedule": settings.discovery_interval_minutes * 60.0,
        },
    },
)
