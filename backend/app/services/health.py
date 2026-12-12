"""System health: database, Redis, worker heartbeat, and per-agent run statistics."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.enums import TaskStatus
from app.db.models import AgentRun

HEARTBEAT_KEY = "jh:worker:heartbeat"


def _redis() -> Any:
    from redis.asyncio import Redis

    return Redis.from_url(get_settings().redis_url, socket_timeout=2, socket_connect_timeout=2)


async def write_heartbeat(now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    client = _redis()
    try:
        ttl = get_settings().worker_heartbeat_seconds * 5
        await client.set(HEARTBEAT_KEY, now.isoformat(), ex=ttl)
    finally:
        await client.aclose()


async def _redis_status() -> tuple[str, float | None]:
    client = _redis()
    try:
        await client.ping()
        raw = await client.get(HEARTBEAT_KEY)
    except Exception:
        return "unavailable", None
    finally:
        await client.aclose()
    if not raw:
        return "ok", None
    beat = datetime.fromisoformat(raw.decode() if isinstance(raw, bytes) else raw)
    return "ok", (datetime.now(UTC) - beat).total_seconds()


async def agent_stats(session: AsyncSession, user_id: uuid.UUID,
                      now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    since = now - timedelta(hours=24)
    rows = (await session.execute(
        select(AgentRun.agent,
               func.max(case((AgentRun.status == TaskStatus.SUCCEEDED, AgentRun.finished_at))),
               func.max(case((AgentRun.status == TaskStatus.FAILED, AgentRun.finished_at))),
               func.count(case(((AgentRun.status == TaskStatus.FAILED)
                                & (AgentRun.started_at >= since), 1))),
               func.count(case(((AgentRun.status == TaskStatus.SUCCEEDED)
                                & (AgentRun.started_at >= since), 1))),
               func.count(case((AgentRun.status == TaskStatus.RUNNING, 1))))
        .where(AgentRun.user_id == user_id).group_by(AgentRun.agent)
        .order_by(AgentRun.agent))).all()
    out = []
    for agent, ok_at, failed_at, failed_24h, ok_24h, running in rows:
        total = failed_24h + ok_24h
        state = "ok"
        if total and failed_24h / total >= 0.5:
            state = "failing"
        elif failed_24h:
            state = "degraded"
        out.append({"agent": agent, "state": state, "last_success_at": ok_at,
                    "last_failure_at": failed_at, "failures_24h": failed_24h,
                    "successes_24h": ok_24h, "running": running})
    return out


async def system_health(session: AsyncSession, user_id: uuid.UUID) -> dict[str, Any]:
    settings = get_settings()
    try:
        await session.execute(text("SELECT 1"))
        database = "ok"
    except Exception:
        database = "unavailable"
    redis_state, beat_age = await _redis_status()
    if settings.celery_eager:
        worker = "inline"
    elif beat_age is None:
        worker = "unknown"
    else:
        worker = "ok" if beat_age <= settings.worker_heartbeat_seconds * 3 else "stale"
    agents = await agent_stats(session, user_id)
    overall = "ok"
    if database != "ok" or redis_state != "ok" or worker in ("stale", "unknown"):
        overall = "degraded"
    if any(a["state"] == "failing" for a in agents):
        overall = "degraded"
    return {"status": overall, "database": database, "redis": redis_state, "worker": worker,
            "worker_heartbeat_age_seconds": round(beat_age, 1) if beat_age is not None else None,
            "agents": agents, "checked_at": datetime.now(UTC)}
