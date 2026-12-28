"""Application lifecycle: one row per user and job, legal transitions only, single writer.

* The (user_id, job_posting_id) unique constraint makes a second application impossible.
* `idempotency_key` is derived from user and job, so retries of "create" converge.
* Every status change appends an ApplicationEvent (append-only at the database level).
* `acquire_lock` is an atomic conditional UPDATE: at most one worker or agent holds an
  application at a time, and a crashed holder's lock expires.
"""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, exists, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.ids import uuid7
from app.db.enums import ApplicationStatus as S
from app.db.enums import ApprovalStatus
from app.db.models import Application, ApplicationEvent, ApprovalRequest

TRANSITIONS: dict[S, set[S]] = {
    S.DISCOVERED: {S.SHORTLISTED, S.ANALYZED, S.WITHDRAWN, S.CLOSED, S.FAILED},
    S.SHORTLISTED: {S.ANALYZED, S.WITHDRAWN, S.CLOSED, S.FAILED},
    S.ANALYZED: {S.MATERIALS_PREPARED, S.WITHDRAWN, S.CLOSED, S.FAILED},
    S.MATERIALS_PREPARED: {S.PENDING_APPROVAL, S.READY_TO_SUBMIT, S.MATERIALS_PREPARED,
                           S.WITHDRAWN, S.CLOSED, S.FAILED},
    S.PENDING_APPROVAL: {S.READY_TO_SUBMIT, S.MATERIALS_PREPARED, S.WITHDRAWN, S.CLOSED,
                         S.FAILED},
    S.READY_TO_SUBMIT: {S.SUBMITTING, S.PENDING_APPROVAL, S.MATERIALS_PREPARED, S.WITHDRAWN,
                        S.CLOSED, S.FAILED},
    S.SUBMITTING: {S.APPLIED, S.SUBMISSION_UNCERTAIN, S.READY_TO_SUBMIT, S.FAILED},
    S.SUBMISSION_UNCERTAIN: {S.APPLIED, S.READY_TO_SUBMIT, S.FAILED},
    S.APPLIED: {S.UNDER_REVIEW, S.INTERVIEW, S.REJECTED, S.OFFER, S.WITHDRAWN, S.CLOSED},
    S.UNDER_REVIEW: {S.INTERVIEW, S.REJECTED, S.OFFER, S.WITHDRAWN, S.CLOSED},
    S.INTERVIEW: {S.INTERVIEW, S.REJECTED, S.OFFER, S.WITHDRAWN, S.CLOSED},
    S.OFFER: {S.WITHDRAWN, S.CLOSED},
    S.REJECTED: {S.CLOSED},
    S.WITHDRAWN: set(),
    S.FAILED: {S.ANALYZED, S.MATERIALS_PREPARED, S.READY_TO_SUBMIT, S.CLOSED},
    S.CLOSED: set(),
}
# Statuses the user may set by hand when tracking outcomes reported outside the system.
USER_SETTABLE = {S.UNDER_REVIEW, S.INTERVIEW, S.REJECTED, S.OFFER, S.WITHDRAWN, S.CLOSED,
                 S.APPLIED}
# Before anything was submitted, an application may be advanced in several steps at once.
# Longer than a worker task may run (15 minutes, workers/celery_app.py), so a lock never
# expires under a run that is still filling or submitting a form.
LOCK_TTL = timedelta(minutes=20)
# Evidence keys of timeline notes that do not change the status.
STOPPED, REQUESTED = "stopped", "requested"
NOT_RESTARTABLE = (S.READY_TO_SUBMIT, S.SUBMITTING, S.SUBMISSION_UNCERTAIN, S.APPLIED,
                   S.UNDER_REVIEW, S.INTERVIEW, S.OFFER, S.REJECTED, S.WITHDRAWN, S.CLOSED)
# Promises about one application that outrank the automation settings:
CHECK_FIRST = "check_first"  # never send it without the user's Send
CHECK_DOCUMENTS = "check_documents"  # never send it with documents the user has not approved
PRE_SUBMISSION_ORDER = [S.DISCOVERED, S.SHORTLISTED, S.ANALYZED, S.MATERIALS_PREPARED]


def idempotency_key(user_id: uuid.UUID, job_id: uuid.UUID) -> str:
    return hashlib.sha256(f"apply:{user_id}:{job_id}".encode()).hexdigest()


async def get_or_create(
    session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID, actor: str
) -> Application:
    stmt = insert(Application).values(
        id=uuid7(), user_id=user_id, job_posting_id=job_id, status=S.DISCOVERED,
        idempotency_key=idempotency_key(user_id, job_id), confirmation={},
    ).on_conflict_do_nothing().returning(Application.id)
    new_id = await session.scalar(stmt)
    app = await session.scalar(select(Application).where(
        Application.user_id == user_id, Application.job_posting_id == job_id))
    assert app is not None
    if new_id is not None:
        session.add(ApplicationEvent(id=uuid7(), user_id=user_id, application_id=app.id,
                                     from_status=None, to_status=S.DISCOVERED, actor=actor,
                                     evidence={}))
    return app


async def get(session: AsyncSession, user_id: uuid.UUID, app_id: uuid.UUID) -> Application:
    app = await session.get(Application, app_id)
    if app is None or app.user_id != user_id:
        raise NotFoundError("Application not found")
    return app


async def transition(
    session: AsyncSession, app: Application, to: S, actor: str,
    evidence: dict[str, Any] | None = None,
) -> Application:
    current = S(app.status)
    if to not in TRANSITIONS[current]:
        raise ConflictError(f"Cannot move an application from {current} to {to}")
    app.status = to
    if to == S.APPLIED and app.submitted_at is None:
        app.submitted_at = datetime.now(UTC)
    session.add(ApplicationEvent(id=uuid7(), user_id=app.user_id, application_id=app.id,
                                 from_status=current, to_status=to, actor=actor,
                                 evidence=evidence or {}))
    await session.flush()
    return app


async def promised(session: AsyncSession, app_id: uuid.UUID, *promises: str) -> bool:
    """Was any of these promised for this application? They are kept on the append-only
    timeline, so no retry, answered question or second run can lose one."""
    return bool(await session.scalar(select(exists().where(
        ApplicationEvent.application_id == app_id,
        or_(*(ApplicationEvent.evidence.has_key(p) for p in promises))))))


def note(session: AsyncSession, app: Application, actor: str,
         evidence: dict[str, Any]) -> None:
    """Add to the timeline without changing the status."""
    session.add(ApplicationEvent(id=uuid7(), user_id=app.user_id, application_id=app.id,
                                 from_status=app.status, to_status=app.status, actor=actor,
                                 evidence=evidence))


async def drop_pending_requests(session: AsyncSession, app_id: uuid.UUID) -> None:
    """The user dealt with the application themselves: nothing is left to ask them."""
    await session.execute(
        update(ApprovalRequest).where(ApprovalRequest.application_id == app_id,
                                      ApprovalRequest.status == ApprovalStatus.PENDING)
        .values(status=ApprovalStatus.SUPERSEDED, decided_at=datetime.now(UTC)))


async def advance_to(session: AsyncSession, app: Application, to: S, actor: str,
                     evidence: dict[str, Any] | None = None) -> Application:
    """Walk forward through the pre-submission steps (idempotent if already there)."""
    current = S(app.status)
    if current == to:
        return app
    if current in PRE_SUBMISSION_ORDER and to in PRE_SUBMISSION_ORDER:
        start = PRE_SUBMISSION_ORDER.index(current)
        end = PRE_SUBMISSION_ORDER.index(to)
        if end < start:
            return app  # never move backwards implicitly
        for step in PRE_SUBMISSION_ORDER[start + 1:end + 1]:
            if step == S.SHORTLISTED:
                continue
            await transition(session, app, step, actor, evidence)
        return app
    return await transition(session, app, to, actor, evidence)


async def acquire_lock(
    session: AsyncSession, app_id: uuid.UUID, owner: str, ttl: timedelta = LOCK_TTL
) -> bool:
    now = datetime.now(UTC)
    result = await session.execute(
        update(Application)
        .where(Application.id == app_id,
               or_(Application.locked_until.is_(None), Application.locked_until < now,
                   Application.locked_by == owner))
        .values(locked_by=owner, locked_until=now + ttl)
        .returning(Application.id)
        .execution_options(synchronize_session=False)
    )
    return result.scalar() is not None


async def release_lock(session: AsyncSession, app_id: uuid.UUID, owner: str) -> None:
    await session.execute(
        update(Application).where(Application.id == app_id, Application.locked_by == owner)
        .values(locked_by=None, locked_until=None)
        .execution_options(synchronize_session=False)
    )


async def events(session: AsyncSession, app_id: uuid.UUID) -> list[ApplicationEvent]:
    return list((await session.scalars(
        select(ApplicationEvent).where(ApplicationEvent.application_id == app_id)
        .order_by(ApplicationEvent.created_at, ApplicationEvent.id))).all())


MANUAL_APPLY_FROM = {S.DISCOVERED, S.SHORTLISTED, S.ANALYZED, S.MATERIALS_PREPARED,
                     S.PENDING_APPROVAL, S.READY_TO_SUBMIT, S.FAILED, S.SUBMISSION_UNCERTAIN}


async def mark_applied_manually(session: AsyncSession, app: Application,
                                evidence: dict[str, Any]) -> Application:
    """The user applied outside the system. Recorded as the user's action, never an agent's."""
    current = S(app.status)
    if current == S.APPLIED:
        return app
    if current not in MANUAL_APPLY_FROM:
        raise ConflictError(f"Cannot mark an application that is {current} as applied")
    app.status = S.APPLIED
    app.submitted_at = datetime.now(UTC)
    session.add(ApplicationEvent(id=uuid7(), user_id=app.user_id, application_id=app.id,
                                 from_status=current, to_status=S.APPLIED, actor="user",
                                 evidence={**evidence, "manual": True}))
    await session.flush()
    return app


def needs_you_clause() -> ColumnElement[bool]:
    """An application waiting on the user: an approval, a CAPTCHA or sign-in to finish by
    hand, questions to answer, or a submission to confirm. One definition for the list, the
    Overview card and the summary count, so they always agree."""
    return or_(Application.status.in_([S.PENDING_APPROVAL,
                                       S.SUBMISSION_UNCERTAIN]),
               exists().where(ApprovalRequest.application_id == Application.id,
                              ApprovalRequest.status == ApprovalStatus.PENDING))
