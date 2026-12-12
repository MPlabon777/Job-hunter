"""Application Tracking agent: keeps every application's state truthful and recovers work that
a crashed worker, browser or external service left half done.

One sweep, per user, does only safe, idempotent repairs:

* releases application locks whose holder died (the lock's TTL passed);
* marks a submission that never finished (SUBMITTING, lock expired) as SUBMISSION_UNCERTAIN.
  It never assumes the click did not happen: an uncertain submission is resolved only by an
  ATS status check or by the user;
* checks uncertain submissions with the ATS once the grace period has passed;
* expires approvals past their deadline; an expired submission approval puts the application
  back to READY_TO_SUBMIT, so nothing is submitted on a stale preview;
* marks agent runs that stopped without finishing as FAILED;
* closes applications that were never submitted when the job posting closes;
* reminds the user once to follow up on applications with no news for two weeks.

The sweep never submits anything and never moves an application backwards past a point where
it might already have been submitted.
"""

import uuid
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.application import agent as application_agent
from app.agents.base import agent_run
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.enums import ApplicationStatus as S
from app.db.enums import ApprovalStatus, JobStatus, TaskStatus
from app.db.models import (
    AgentRun,
    Application,
    ApplicationEvent,
    ApprovalRequest,
    JobPosting,
    Notification,
)
from app.services import applications as apps
from app.services.notifications import notify

log = get_logger(__name__)
ACTOR = "tracking_agent"
STUCK_RUN_AFTER = timedelta(minutes=30)
FOLLOW_UP_AFTER = timedelta(days=14)
NOT_SUBMITTED = (S.DISCOVERED, S.SHORTLISTED, S.ANALYZED, S.MATERIALS_PREPARED,
                 S.PENDING_APPROVAL, S.READY_TO_SUBMIT, S.FAILED)


class SweepReport(BaseModel):
    released_locks: int = 0
    stale_submissions: list[uuid.UUID] = Field(default_factory=list)
    verified: dict[str, str] = Field(default_factory=dict)  # application id -> status after
    expired_approvals: int = 0
    reopened_for_submission: list[uuid.UUID] = Field(default_factory=list)
    failed_runs: int = 0
    closed_applications: list[uuid.UUID] = Field(default_factory=list)
    follow_ups: int = 0


def _unlocked(now: datetime):  # type: ignore[no-untyped-def]
    return (Application.locked_until.is_(None)) | (Application.locked_until < now)


async def _already_notified(session: AsyncSession, type_: str, link: str) -> bool:
    return bool(await session.scalar(select(exists().where(
        Notification.type == type_, Notification.link == link))))


async def _repair(session: AsyncSession, user_id: uuid.UUID, now: datetime,
                  report: SweepReport, own_run_id: uuid.UUID) -> None:
    settings = get_settings()

    # A submission whose worker vanished: the click may or may not have happened.
    stale_before = now - timedelta(seconds=settings.submit_timeout_seconds * 2)
    for app in (await session.scalars(select(Application).where(
            Application.status == S.SUBMITTING, _unlocked(now),
            Application.updated_at < stale_before))).all():
        await apps.transition(session, app, S.SUBMISSION_UNCERTAIN, ACTOR,
                              {"reason": "the submission did not finish (worker stopped)"})
        notify(session, user_id, "submission_uncertain", "Please confirm a submission",
               "A submission was interrupted. We will check with the employer's system; "
               "nothing will be resubmitted until it is confirmed.", f"/applications/{app.id}")
        report.stale_submissions.append(app.id)

    # updated_at is kept: releasing a dead lock is not a change to the application.
    released = await session.execute(
        update(Application).where(Application.locked_until < now)
        .values(locked_by=None, locked_until=None, updated_at=Application.updated_at)
        .returning(Application.id).execution_options(synchronize_session=False))
    report.released_locks = len(released.all())

    for approval in (await session.scalars(select(ApprovalRequest).where(
            ApprovalRequest.status == ApprovalStatus.PENDING,
            ApprovalRequest.expires_at.is_not(None),
            ApprovalRequest.expires_at < now))).all():
        approval.status = ApprovalStatus.EXPIRED
        approval.decided_at = now
        report.expired_approvals += 1
        if approval.kind != "submission" or approval.application_id is None:
            continue
        waiting = await session.scalar(select(Application).where(
            Application.id == approval.application_id, _unlocked(now)))
        if waiting is not None and waiting.status == S.PENDING_APPROVAL:
            await apps.transition(session, waiting, S.READY_TO_SUBMIT, ACTOR,
                                  {"reason": "submission approval expired",
                                   "approval_id": str(approval.id)})
            notify(session, user_id, "approval_expired", "Submission approval expired",
                   "Prepare the submission again to review a fresh preview.",
                   f"/applications/{waiting.id}")
            report.reopened_for_submission.append(waiting.id)

    stuck = await session.execute(
        update(AgentRun).where(AgentRun.status == TaskStatus.RUNNING, AgentRun.id != own_run_id,
                               AgentRun.started_at < now - STUCK_RUN_AFTER)
        .values(status=TaskStatus.FAILED, finished_at=now,
                error="The run did not finish (worker or browser stopped)")
        .returning(AgentRun.id).execution_options(synchronize_session=False))
    report.failed_runs = len(stuck.all())

    closed_rows = (await session.execute(
        select(Application, JobPosting.title).join(
            JobPosting, JobPosting.id == Application.job_posting_id)
        .where(Application.status.in_(NOT_SUBMITTED), JobPosting.status == JobStatus.CLOSED,
               _unlocked(now)))).all()
    for app, _title in closed_rows:
        await apps.transition(session, app, S.CLOSED, ACTOR,
                              {"reason": "the job posting was closed"})
        for pending in (await session.scalars(select(ApprovalRequest).where(
                ApprovalRequest.application_id == app.id,
                ApprovalRequest.status == ApprovalStatus.PENDING))).all():
            pending.status = ApprovalStatus.SUPERSEDED
        report.closed_applications.append(app.id)
    if closed_rows:
        n = len(closed_rows)
        notify(session, user_id, "applications_closed",
               f"{n} job{'s' if n != 1 else ''} closed before you applied",
               "Their applications were closed. Nothing was submitted.", "/applications")

    quiet = (await session.scalars(select(Application).where(
        Application.status == S.APPLIED, Application.submitted_at < now - FOLLOW_UP_AFTER,
        ~exists().where(ApplicationEvent.application_id == Application.id,
                        ApplicationEvent.created_at > now - FOLLOW_UP_AFTER)))).all()
    for app in quiet:
        link = f"/applications/{app.id}"
        if not await _already_notified(session, "follow_up", link):
            notify(session, user_id, "follow_up", "No news for two weeks",
                   "Consider following up, or update the status if you heard back.", link)
            report.follow_ups += 1


async def _uncertain_due(session: AsyncSession, now: datetime) -> list[uuid.UUID]:
    last_uncertain = (select(ApplicationEvent.application_id,
                             ApplicationEvent.created_at.label("at"))
                      .where(ApplicationEvent.to_status == S.SUBMISSION_UNCERTAIN)
                      .order_by(ApplicationEvent.application_id,
                                ApplicationEvent.created_at.desc())
                      .distinct(ApplicationEvent.application_id).subquery())
    rows = await session.scalars(
        select(Application.id).join(last_uncertain,
                                    last_uncertain.c.application_id == Application.id)
        .where(Application.status == S.SUBMISSION_UNCERTAIN, _unlocked(now),
               last_uncertain.c.at < now - application_agent.UNCERTAIN_GRACE))
    return list(rows)


async def sweep(deps: application_agent.ApplyDeps, user_id: uuid.UUID, *,
                now: datetime | None = None, verify: bool = True) -> SweepReport:
    """Run all repairs for one user. Safe to run concurrently with itself and other agents:
    every change is conditional on the row's current state and on its lock being free."""
    now = now or datetime.now(UTC)
    report = SweepReport()
    session = await application_agent._session(deps, user_id)
    async with session:
        async with agent_run(session, user_id, "tracking") as rec:
            await _repair(session, user_id, now, report, rec.run.id)
            due = await _uncertain_due(session, now) if verify else []
            rec.log("sweep", released_locks=report.released_locks,
                    stale_submissions=len(report.stale_submissions),
                    expired_approvals=report.expired_approvals, failed_runs=report.failed_runs,
                    closed=len(report.closed_applications), uncertain_due=len(due))
            rec.run.summary = report.model_dump(mode="json")
        await session.commit()

    for app_id in due:
        try:
            status = await application_agent.verify_submission(deps, user_id, app_id,
                                                               notify_unknown=False)
        except Exception as exc:  # an unreachable ATS must not stop the sweep
            log.warning("tracking.verify_failed", application_id=str(app_id),
                        error=type(exc).__name__)
            continue
        report.verified[str(app_id)] = status
        if status == S.SUBMISSION_UNCERTAIN:
            async with await application_agent._session(deps, user_id) as s:
                link = f"/applications/{app_id}"
                if not await _already_notified(s, "submission_uncertain", link):
                    notify(s, user_id, "submission_uncertain", "Please confirm a submission",
                           "The employer's system could not confirm this submission. Check "
                           "your email, then mark it as applied or not submitted.", link)
                    await s.commit()
    if any(report.model_dump().values()):
        log.info("tracking.sweep", user_id=str(user_id),
                 stale=len(report.stale_submissions), verified=len(report.verified),
                 expired=report.expired_approvals, failed_runs=report.failed_runs)
    return report
