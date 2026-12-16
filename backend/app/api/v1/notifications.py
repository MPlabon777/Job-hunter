import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update

from app.api.deps import CurrentUser, SessionDep
from app.core.errors import NotFoundError
from app.db.models import (
    AgentRun,
    Application,
    JobMatch,
    Notification,
    UserJobState,
)
from app.services import applications as apps

router = APIRouter(tags=["notifications and reports"])


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    type: str
    title: str
    body: str | None
    link: str | None
    read_at: datetime | None
    created_at: datetime


@router.get("/notifications", response_model=list[NotificationOut])
async def list_notifications(user: CurrentUser, session: SessionDep,
                             unread_only: bool = False) -> list[NotificationOut]:
    q = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    rows = await session.scalars(q.order_by(Notification.created_at.desc()).limit(100))
    return [NotificationOut.model_validate(n) for n in rows]


@router.post("/notifications/{note_id}/read", response_model=NotificationOut)
async def mark_read(note_id: uuid.UUID, user: CurrentUser,
                    session: SessionDep) -> NotificationOut:
    note = await session.get(Notification, note_id)
    if note is None or note.user_id != user.id:
        raise NotFoundError("Notification not found")
    note.read_at = note.read_at or datetime.now(UTC)
    await session.commit()
    return NotificationOut.model_validate(note)


@router.post("/notifications/read-all", response_model=dict[str, int])
async def mark_all_read(user: CurrentUser, session: SessionDep) -> dict[str, int]:
    result = await session.execute(
        update(Notification).where(Notification.user_id == user.id,
                                   Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC)).returning(Notification.id))
    count = len(result.all())
    await session.commit()
    return {"marked": count}


@router.get("/reports/summary", response_model=dict[str, Any])
async def summary(user: CurrentUser, session: SessionDep, days: int = 30) -> dict[str, Any]:
    """Counts for the dashboard and the analytics page over the last `days` days."""
    days = max(1, min(days, 365))
    since = datetime.now(UTC) - timedelta(days=days)
    uid = user.id

    async def grouped(column: Any, *where: Any) -> dict[str, int]:
        rows = await session.execute(select(column, func.count()).where(*where).group_by(column))
        return {str(k): int(v) for k, v in rows.all()}

    latest = (select(JobMatch.job_posting_id, JobMatch.score, JobMatch.category)
              .where(JobMatch.user_id == uid)
              .distinct(JobMatch.job_posting_id)
              .order_by(JobMatch.job_posting_id, JobMatch.created_at.desc()).subquery())
    categories = {str(k): int(v) for k, v in (await session.execute(
        select(latest.c.category, func.count()).group_by(latest.c.category))).all()}
    avg_score = await session.scalar(select(func.avg(latest.c.score)))
    buckets = {str(k): int(v) for k, v in (await session.execute(
        select((func.floor(latest.c.score / 10) * 10).label("b"), func.count())
        .where(latest.c.score.is_not(None)).group_by("b").order_by("b"))).all()}
    tokens = (await session.execute(
        select(func.coalesce(func.sum(AgentRun.tokens_in), 0),
               func.coalesce(func.sum(AgentRun.tokens_out), 0))
        .where(AgentRun.user_id == uid, AgentRun.started_at >= since))).one()
    return {
        "days": days,
        "jobs_discovered": await session.scalar(select(func.count()).select_from(UserJobState)
                                                .where(UserJobState.user_id == uid,
                                                       UserJobState.created_at >= since)),
        "jobs_by_state": await grouped(UserJobState.state, UserJobState.user_id == uid),
        "matches_by_category": categories,
        "average_score": round(float(avg_score), 1) if avg_score is not None else None,
        "score_histogram": buckets,
        "applications_by_status": await grouped(Application.status,
                                                Application.user_id == uid),
        "applications_submitted": await session.scalar(
            select(func.count()).select_from(Application)
            .where(Application.user_id == uid, Application.submitted_at >= since)),
        # Applications waiting on the user, counted exactly as the "Needs you" list shows them.
        "pending_approvals": await session.scalar(
            select(func.count()).select_from(Application)
            .where(Application.user_id == uid, apps.needs_you_clause())),
        "agent_runs_by_status": await grouped(AgentRun.status, AgentRun.user_id == uid,
                                              AgentRun.started_at >= since),
        "agent_runs_by_agent": await grouped(AgentRun.agent, AgentRun.user_id == uid,
                                             AgentRun.started_at >= since),
        "tokens": {"input": int(tokens[0]), "output": int(tokens[1])},
        "unread_notifications": await session.scalar(
            select(func.count()).select_from(Notification)
            .where(Notification.user_id == uid, Notification.read_at.is_(None))),
    }
