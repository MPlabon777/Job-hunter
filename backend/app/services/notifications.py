"""Notifications: in-app records, optional email and phone push delivery, and digests.

Notification text never includes resume content, answers or contact details: only job
titles, companies, counts and links inside the app. Email and push repeat exactly that text.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.db.enums import ApplicationStatus, MatchCategory
from app.db.models import (
    Application,
    ApplicationEvent,
    Company,
    JobMatch,
    JobPosting,
    Notification,
    User,
    UserPreferences,
)
from app.db.session import set_session_user
from app.schemas.profile import NotificationSettings
from app.services import applications as apps
from app.services.email import EmailSender, OutgoingEmail
from app.services.push import TAGS, URGENT_TYPES, PushMessage, PushSender

log = get_logger(__name__)
# Interview reminders have a switch of their own, checked before they are created.
ALWAYS_SENT = ("interview_soon",)
EMAIL_WINDOW = timedelta(hours=24)  # undelivered notifications older than this are not emailed


def settings_for(prefs: UserPreferences | None) -> NotificationSettings:
    raw: dict[str, Any] = (prefs.notification_settings if prefs else None) or {}
    try:
        return NotificationSettings.model_validate(raw)
    except ValueError:
        return NotificationSettings()


def notify(session: AsyncSession, user_id: uuid.UUID, type_: str, title: str,
           body: str | None = None, link: str | None = None) -> Notification:
    note = Notification(id=uuid7(), user_id=user_id, type=type_, title=title[:300], body=body,
                        link=link, channel="in_app")
    session.add(note)
    return note


def _email_for(note: Notification) -> tuple[str, str]:
    base = get_settings().app_base_url.rstrip("/")
    lines = [note.title, ""]
    if note.body:
        lines += [note.body, ""]
    if note.link:
        lines += [f"Open: {base}{note.link}", ""]
    lines.append("You can change email notifications under Preferences in Job-Hunter.")
    return f"Job-Hunter: {note.title}", "\n".join(lines)


async def deliver_email(session: AsyncSession, user_id: uuid.UUID, sender: EmailSender, *,
                        now: datetime | None = None) -> int:
    """Email this user's undelivered notifications of the types they chose. A notification is
    marked sent only after the mail server accepted it, so a failure is retried next run."""
    if not sender.enabled:
        return 0
    await set_session_user(session, user_id)
    now = now or datetime.now(UTC)
    prefs = await session.get(UserPreferences, user_id)
    cfg = settings_for(prefs)
    user = await session.get(User, user_id)
    if not cfg.email_enabled or user is None or not user.is_active:
        return 0
    notes = (await session.scalars(select(Notification).where(
        Notification.sent_at.is_(None), Notification.type.in_([*cfg.email_types, *ALWAYS_SENT]),
        Notification.created_at >= now - EMAIL_WINDOW)
        .order_by(Notification.created_at).limit(50))).all()
    sent = 0
    for note in notes:
        subject, text = _email_for(note)
        try:
            await sender.send(OutgoingEmail(to=user.email, subject=subject, text=text))
        except Exception as exc:
            log.warning("email.send_failed", user_id=str(user_id), type=note.type,
                        error=type(exc).__name__)
            break  # the server is likely down; try again next run
        note.sent_at = datetime.now(UTC)
        sent += 1
        await session.commit()
    return sent


async def deliver_push(session: AsyncSession, user_id: uuid.UUID, sender: PushSender, *,
                       now: datetime | None = None) -> int:
    """Push this user's undelivered notifications of the types they chose to their ntfy
    topic. Marked pushed only after ntfy accepted it, so a failure is retried next run.
    Notifications from before the topic was saved are not pushed (EMAIL_WINDOW)."""
    await set_session_user(session, user_id)
    now = now or datetime.now(UTC)
    prefs = await session.get(UserPreferences, user_id)
    user = await session.get(User, user_id)
    if prefs is None or not prefs.push_url or user is None or not user.is_active:
        return 0
    cfg = settings_for(prefs)
    notes = (await session.scalars(select(Notification).where(
        Notification.pushed_at.is_(None), Notification.type.in_([*cfg.push_types, *ALWAYS_SENT]),
        Notification.created_at >= now - EMAIL_WINDOW)
        .order_by(Notification.created_at).limit(50))).all()
    base = get_settings().app_base_url.rstrip("/")
    sent = 0
    for note in notes:
        message = PushMessage(title=note.title, text=note.body or note.title,
                              click_url=f"{base}{note.link}" if note.link else None,
                              urgent=note.type in URGENT_TYPES, tag=TAGS.get(note.type))
        try:
            await sender.send(prefs.push_url, prefs.push_token, message)
        except Exception as exc:
            log.warning("push.send_failed", user_id=str(user_id), type=note.type,
                        error=type(exc).__name__)
            break  # ntfy is likely unreachable; try again next run
        note.pushed_at = datetime.now(UTC)
        sent += 1
        await session.commit()
    return sent


class Digest(BaseModel):
    period: Literal["daily", "weekly"]
    new_matches: int
    strong_matches: int
    applications_prepared: int
    applications_submitted: int
    status_changes: int
    pending_approvals: int
    submitted_jobs: list[str] = []  # "Title at Company", newest first, at most 10
    waiting_jobs: list[str] = []  # applications that need the user, at most 5

    def is_empty(self) -> bool:
        return not any((self.new_matches, self.applications_prepared,
                        self.applications_submitted, self.status_changes,
                        self.pending_approvals))


async def build_digest(session: AsyncSession, user_id: uuid.UUID,
                       period: Literal["daily", "weekly"], *,
                       now: datetime | None = None) -> Digest:
    await set_session_user(session, user_id)
    now = now or datetime.now(UTC)
    since = now - (timedelta(days=1) if period == "daily" else timedelta(days=7))

    async def count(q: Any) -> int:
        return int(await session.scalar(q) or 0)

    def named(rows: Any) -> list[str]:
        return [t + (f" at {c}" if c else "") for t, c in rows]

    def jobs(*where: Any) -> Any:
        return (select(JobPosting.title, Company.name).select_from(Application)
                .join(JobPosting, JobPosting.id == Application.job_posting_id)
                .outerjoin(Company, Company.id == JobPosting.company_id).where(*where))

    tracked = [s.value for s in (ApplicationStatus.UNDER_REVIEW, ApplicationStatus.INTERVIEW,
                                 ApplicationStatus.REJECTED, ApplicationStatus.OFFER)]
    return Digest(
        period=period,
        new_matches=await count(select(func.count(func.distinct(JobMatch.job_posting_id)))
                                .where(JobMatch.created_at >= since,
                                       JobMatch.hard_filter_passed.is_(True))),
        strong_matches=await count(select(func.count(func.distinct(JobMatch.job_posting_id)))
                                   .where(JobMatch.created_at >= since,
                                          JobMatch.category == MatchCategory.HIGH)),
        applications_prepared=await count(
            select(func.count(func.distinct(ApplicationEvent.application_id))).where(
                ApplicationEvent.created_at >= since,
                ApplicationEvent.to_status == ApplicationStatus.MATERIALS_PREPARED)),
        applications_submitted=await count(select(func.count()).select_from(Application)
                                           .where(Application.submitted_at >= since)),
        status_changes=await count(select(func.count()).select_from(ApplicationEvent).where(
            ApplicationEvent.created_at >= since, ApplicationEvent.to_status.in_(tracked))),
        pending_approvals=await count(select(func.count()).select_from(Application)
                                      .where(apps.needs_you_clause())),
        submitted_jobs=named((await session.execute(
            jobs(Application.submitted_at >= since)
            .order_by(Application.submitted_at.desc()).limit(10))).all()),
        waiting_jobs=named((await session.execute(
            jobs(apps.needs_you_clause()).order_by(Application.updated_at.desc())
            .limit(5))).all()),
    )


async def send_digest(session: AsyncSession, user_id: uuid.UUID,
                      period: Literal["daily", "weekly"], *,
                      now: datetime | None = None) -> Notification | None:
    """Add a digest notification if the user wants this period and something happened.
    Email delivery, if enabled, picks it up like any other notification."""
    await set_session_user(session, user_id)
    prefs = await session.get(UserPreferences, user_id)
    if settings_for(prefs).digest != period:
        return None
    digest = await build_digest(session, user_id, period, now=now)
    if digest.is_empty():
        return None
    word = "Today" if period == "daily" else "This week"
    parts = [f"{digest.new_matches} new matching jobs ({digest.strong_matches} strong)",
             f"{digest.applications_prepared} applications prepared",
             f"{digest.applications_submitted} submitted",
             f"{digest.status_changes} status updates",
             f"{digest.pending_approvals} waiting for your approval"]
    body = "; ".join(parts) + "."
    if digest.submitted_jobs:
        body += "\n\nApplied to:\n" + "\n".join(f"- {j}" for j in digest.submitted_jobs)
    if digest.waiting_jobs:
        body += "\n\nWaiting on you:\n" + "\n".join(f"- {j}" for j in digest.waiting_jobs)
    note = notify(session, user_id, "digest", f"{word} in your job search", body,
                  "/applications" if digest.waiting_jobs else "/reports")
    await session.commit()
    return note
