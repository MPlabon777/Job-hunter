import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update

from app.api.deps import CurrentUser, SessionDep
from app.core.config import get_settings
from app.core.errors import NotFoundError, ValidationFailed
from app.db.models import (
    AgentRun,
    Application,
    JobMatch,
    Notification,
    UserJobState,
    UserPreferences,
)
from app.services import applications as apps
from app.services import audit
from app.services.push import PushMessage, PushUrlError, get_push_sender, validate_push_url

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


# --- phone push (ntfy) ----------------------------------------------------------------------

class PushIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=10, max_length=1000)
    token: str | None = Field(default=None, max_length=500)


class PushOut(BaseModel):
    configured: bool
    host: str | None = None  # the topic URL itself is a secret and is never sent back
    protected: bool = False


def _push_out(prefs: UserPreferences) -> PushOut:
    if not prefs.push_url:
        return PushOut(configured=False)
    return PushOut(configured=True, host=urlsplit(prefs.push_url).hostname,
                   protected=bool(prefs.push_token))


async def _user_prefs(session: SessionDep, user_id: uuid.UUID) -> UserPreferences:
    prefs = await session.get(UserPreferences, user_id)
    if prefs is None:
        raise NotFoundError("Preferences not found")
    return prefs


@router.get("/notifications/push", response_model=PushOut)
async def get_push(user: CurrentUser, session: SessionDep) -> PushOut:
    return _push_out(await _user_prefs(session, user.id))


@router.put("/notifications/push", response_model=PushOut)
async def set_push(body: PushIn, user: CurrentUser, session: SessionDep) -> PushOut:
    try:
        url = validate_push_url(body.url)
    except PushUrlError as exc:
        raise ValidationFailed(str(exc)) from exc
    prefs = await _user_prefs(session, user.id)
    prefs.push_url, prefs.push_token = url, (body.token or "").strip() or None
    await audit.record(session, action="notifications.push_set", user_id=user.id,
                       details={"host": urlsplit(url).hostname})
    await session.commit()
    return _push_out(prefs)


@router.delete("/notifications/push", response_model=PushOut)
async def clear_push(user: CurrentUser, session: SessionDep) -> PushOut:
    prefs = await _user_prefs(session, user.id)
    prefs.push_url = prefs.push_token = None
    await audit.record(session, action="notifications.push_cleared", user_id=user.id)
    await session.commit()
    return _push_out(prefs)


@router.post("/notifications/push/test", response_model=dict[str, bool])
async def test_push(user: CurrentUser, session: SessionDep) -> dict[str, bool]:
    """Send one test alert now, so the user can check it reaches the phone."""
    prefs = await _user_prefs(session, user.id)
    if not prefs.push_url:
        raise ValidationFailed("Save an ntfy topic URL first")
    message = PushMessage(title="Job-Hunter test alert",
                          text="Phone alerts work. You'll hear about every application here.",
                          click_url=get_settings().app_base_url.rstrip("/") + "/applications",
                          tag="bell")
    try:
        await get_push_sender().send(prefs.push_url, prefs.push_token, message)
    except Exception as exc:
        raise ValidationFailed(f"The alert did not go through ({exc})",
                               code="push_failed") from exc
    return {"sent": True}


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
