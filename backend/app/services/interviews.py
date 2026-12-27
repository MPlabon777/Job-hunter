"""The interview calendar: booked interviews, calendar files and day-before reminders."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import Row, Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError
from app.core.ids import uuid7
from app.db.enums import ApplicationStatus as S
from app.db.models import Application, Company, Interview, JobPosting, Notification, UserPreferences
from app.db.session import set_session_user
from app.schemas.interviews import InterviewIn, InterviewOut, InterviewUpdate
from app.services import applications as apps
from app.services.notifications import notify, settings_for

REMIND_BEFORE = timedelta(hours=24)
_Row = Row[Interview, uuid.UUID, S, str, str | None]


def _query() -> Select[Interview, uuid.UUID, S, str, str | None]:
    return (select(Interview, JobPosting.id, Application.status, JobPosting.title, Company.name)
            .join(Application, Application.id == Interview.application_id)
            .join(JobPosting, JobPosting.id == Application.job_posting_id)
            .outerjoin(Company, Company.id == JobPosting.company_id))


def _out(row: _Row) -> InterviewOut:
    i, job_id, status, title, company = row
    return InterviewOut(id=i.id, application_id=i.application_id, job_id=job_id,
                        job_title=title, company=company, status=status, starts_at=i.starts_at,
                        duration_minutes=i.duration_minutes, kind=i.kind, place=i.place,
                        notes=i.notes)


async def listing(session: AsyncSession, user_id: uuid.UUID, start: datetime | None = None,
                  end: datetime | None = None) -> list[InterviewOut]:
    q = _query().where(Interview.user_id == user_id)
    if start:
        q = q.where(Interview.starts_at >= start)
    if end:
        q = q.where(Interview.starts_at < end)
    return [_out(r) for r in await session.execute(q.order_by(Interview.starts_at).limit(500))]


async def one(session: AsyncSession, user_id: uuid.UUID, interview_id: uuid.UUID) -> InterviewOut:
    row = (await session.execute(_query().where(
        Interview.id == interview_id, Interview.user_id == user_id))).first()
    if row is None:
        raise NotFoundError("Interview not found")
    return _out(row)


async def _get(session: AsyncSession, user_id: uuid.UUID, interview_id: uuid.UUID) -> Interview:
    row = await session.get(Interview, interview_id)
    if row is None or row.user_id != user_id:
        raise NotFoundError("Interview not found")
    return row


async def book(session: AsyncSession, user_id: uuid.UUID, body: InterviewIn) -> uuid.UUID:
    """Save the interview and move the application to Interview, as the invitation implies."""
    app = await apps.get(session, user_id, body.application_id)
    if app.status in (S.APPLIED, S.UNDER_REVIEW):
        owner = f"user:{user_id}"
        if not await apps.acquire_lock(session, app.id, owner):
            raise ConflictError("This application is being processed; try again shortly")
        await apps.transition(session, app, S.INTERVIEW, "user", {"note": "Interview booked"})
        await apps.release_lock(session, app.id, owner)
    elif app.status not in (S.INTERVIEW, S.OFFER):
        raise ConflictError("Mark this application as applied before adding an interview")
    row = Interview(id=uuid7(), user_id=user_id, **body.model_dump())
    session.add(row)
    await session.flush()
    return row.id


async def update(session: AsyncSession, user_id: uuid.UUID, interview_id: uuid.UUID,
                 body: InterviewUpdate) -> None:
    row = await _get(session, user_id, interview_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is None and field not in ("place", "notes"):
            continue
        if field == "starts_at" and value != row.starts_at:
            row.reminded_at = None  # a moved interview gets a new reminder
        setattr(row, field, value)
    await session.flush()


async def remove(session: AsyncSession, user_id: uuid.UUID, interview_id: uuid.UUID) -> None:
    await session.delete(await _get(session, user_id, interview_id))


def _ics_text(value: str) -> str:
    return (value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n"))


def _fold(line: str) -> str:
    """Calendar lines are at most 75 bytes; longer ones continue after a space (RFC 5545)."""
    out, current = [], ""
    for ch in line:
        if len((current + ch).encode()) > 74:
            out.append(current)
            current = " "
        current += ch
    return "\r\n".join([*out, current])


def ics(i: InterviewOut) -> str:
    """One event for Apple, Google or Outlook calendars, with an alert an hour before."""
    def stamp(t: datetime) -> str:
        return t.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    link = f"{get_settings().app_base_url.rstrip('/')}/jobs/{i.job_id}/prep"
    title = f"Interview: {i.job_title}" + (f" at {i.company}" if i.company else "")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Job-Hunter//Interviews//EN",
             "BEGIN:VEVENT", f"UID:{i.id}@job-hunter", f"DTSTAMP:{stamp(datetime.now(UTC))}",
             f"DTSTART:{stamp(i.starts_at)}",
             f"DTEND:{stamp(i.starts_at + timedelta(minutes=i.duration_minutes))}",
             f"SUMMARY:{_ics_text(title)}"]
    if i.place:
        lines.append(f"LOCATION:{_ics_text(i.place)}")
    lines.append("DESCRIPTION:" + _ics_text(f"{i.notes}\n\n" if i.notes else "")
                 + _ics_text(f"Prepare: {link}"))
    lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-PT1H",
              f"DESCRIPTION:{_ics_text(title)}", "END:VALARM", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


async def remind(session: AsyncSession, user_id: uuid.UUID,
                 now: datetime | None = None) -> list[Notification]:
    """One notification for each interview that starts within a day."""
    await set_session_user(session, user_id)
    now = now or datetime.now(UTC)
    if not settings_for(await session.get(UserPreferences, user_id)).interview_reminders:
        return []
    rows = await session.execute(_query().where(
        Interview.user_id == user_id, Interview.reminded_at.is_(None),
        Interview.starts_at > now, Interview.starts_at <= now + REMIND_BEFORE)
        .with_for_update(of=Interview, skip_locked=True))
    notes = []
    for interview, job_id, _status, title, company in rows.all():
        hours = round((interview.starts_at - now).total_seconds() / 3600)
        when = "in less than an hour" if hours < 1 else (
            f"in about {hours} hour{'' if hours == 1 else 's'}")
        notes.append(notify(
            session, user_id, "interview_soon",
            f"Interview {when}: {title}" + (f" at {company}" if company else ""),
            "Open it for likely questions and your own examples.", f"/jobs/{job_id}/prep"))
        interview.reminded_at = now
    await session.commit()
    return notes
