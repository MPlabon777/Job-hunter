"""Celery application: Redis broker, persistent queues, beat schedule."""

from celery import Celery
from celery.schedules import crontab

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
    beat_schedule={
        "discovery-for-all-users": {
            "task": "app.workers.tasks.schedule_discovery",
            "schedule": settings.discovery_interval_minutes * 60.0,
        },
        "recovery-sweep": {
            "task": "app.workers.tasks.schedule_recovery",
            "schedule": settings.recovery_interval_minutes * 60.0,
        },
        "deliver-notifications": {  # email and phone push
            "task": "app.workers.tasks.deliver_notifications",
            "schedule": 60.0,
        },
        "interview-reminders": {
            "task": "app.workers.tasks.remind_interviews",
            "schedule": 10 * 60.0,
        },
        "daily-digest": {
            "task": "app.workers.tasks.send_digests",
            "schedule": crontab(hour=8, minute=0),
            "args": ("daily",),
        },
        "weekly-digest": {
            "task": "app.workers.tasks.send_digests",
            "schedule": crontab(hour=8, minute=0, day_of_week="mon"),
            "args": ("weekly",),
        },
        "worker-heartbeat": {
            "task": "app.workers.tasks.heartbeat",
            "schedule": float(settings.worker_heartbeat_seconds),
        },
    },
)
