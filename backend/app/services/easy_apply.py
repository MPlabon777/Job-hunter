"""Easy apply: pick jobs, press Apply once, check each filled application, press Send.

This is a view over the normal applications plus two actions; the orchestrator still does the
work and the Application agent still enforces every limit. What it adds:

* `overview` lists the jobs the autopilot would pick (same rules, no job twice), says up front
  which ones the agents can fill, and gives every application a single plain stage.
* `claim` checks a batch before it is queued, so a tap on Apply can never start a job that is
  already applied to, over today's limit or on a form the agents cannot fill.
* `claim_send` ties Send to the exact preview the user was looking at.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.agents.application.agent import host_allowed
from app.agents.orchestrator import auto_prepare
from app.agents.orchestrator.pick_rules import in_united_states, title_excluded
from app.automation.adapters.registry import can_submit_unattended
from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError
from app.db.enums import ApplicationStatus as S
from app.db.enums import ApprovalStatus, AutomationMode, FactStatus, JobStatus, UserJobStateValue
from app.db.models import (
    Application,
    ApplicationEvent,
    ApprovalRequest,
    Company,
    JobMatch,
    JobPosting,
    ProfileFact,
    UserJobState,
    UserPreferences,
)
from app.schemas.easy_apply import (
    EasyApplyOut,
    EasyApplyStarted,
    EasyItem,
    EasyMatch,
    Skipped,
    Stage,
)
from app.services import answer_profile, taste
from app.services import applications as apps
from app.services.discovery import SHOWN_FOR
from app.sources.normalize import normalize_title

SHOWN = 30
SCANNED = 500
# A queued or running application with no news for this long is reported as stopped. Longer
# than a worker task may run, so a slow form is never mistaken for a dead one.
SILENT_AFTER = apps.LOCK_TTL
RECENT = timedelta(hours=24)  # finished applications stay on the page this long
RESTARTABLE = (S.DISCOVERED, S.SHORTLISTED, S.ANALYZED, S.MATERIALS_PREPARED, S.FAILED)
SENT = (S.APPLIED, S.UNDER_REVIEW, S.INTERVIEW, S.OFFER)


def freshness_band(posted_at: datetime | None, now: datetime) -> str:
    if posted_at is None:
        return "unknown"
    age = now - posted_at
    if age <= timedelta(hours=24):
        return "last_24h"
    if age <= timedelta(days=3):
        return "1_3_days"
    if age <= timedelta(days=7):
        return "4_7_days"
    return "older"


def _skills(evidence: list[str] | None) -> list[str]:
    """Just the skill names; the job page explains the rest of the score."""
    return [e.removeprefix("Skill: ").split(" (")[0] for e in evidence or []
            if e.startswith("Skill: ")]


def by_hand_reason(url: str) -> str | None:
    """Why the agents cannot send this one, or None when they can."""
    if not can_submit_unattended(url):
        return ("This site needs you to sign in, or uses a form the agents don't support. "
                "Open it and let the browser extension fill it.")
    if not host_allowed(url):
        return "Sending to real employer sites is switched off on this server."
    return None


async def _prefs(session: AsyncSession, user_id: uuid.UUID) -> UserPreferences:
    prefs = await session.get(UserPreferences, user_id)
    if prefs is None:
        raise NotFoundError("Preferences not found")
    return prefs


async def offered_jobs(session: AsyncSession, prefs: UserPreferences,
                     now: datetime) -> dict[uuid.UUID, str]:
    """Jobs on offer, best first: id -> apply URL."""
    applied = await auto_prepare.applied_titles(session)
    out: dict[uuid.UUID, str] = {}
    rows = await session.execute(auto_prepare.match_query(prefs, now).limit(SCANNED))
    for job_id, company_id, title, apply_url, location in rows:
        if prefs.us_jobs_only and not in_united_states(location):
            continue
        if title_excluded(title, prefs.excluded_title_words):
            continue
        if company_id is not None:
            key = (company_id, normalize_title(title))
            if key in applied:
                continue
            applied.add(key)
        out[job_id] = apply_url or ""
    return out


def listed_query(user_id: uuid.UUID, now: datetime, *, hidden: bool = False) -> Select[Any]:
    """Open jobs found for the user in the last SHOWN_FOR days, whatever the rules say, with
    no application for them or an equivalent posting. Newest first.
    `hidden` gives the ones the user marked not interested instead."""
    state = UserJobState.state
    other = aliased(JobPosting)
    since = func.coalesce(JobPosting.posted_at, JobPosting.discovered_at)
    return (
        select(JobPosting)
        .join(UserJobState, UserJobState.job_posting_id == JobPosting.id)
        .where(UserJobState.user_id == user_id,
               state == UserJobStateValue.DISMISSED if hidden else state.notin_(
                   (UserJobStateValue.DISMISSED, UserJobStateValue.EXCLUDED)),
               JobPosting.status == JobStatus.ACTIVE, JobPosting.duplicate_of_id.is_(None),
               since >= now - SHOWN_FOR,
               ~exists().where(Application.job_posting_id == JobPosting.id),
               ~exists().where(other.dedup_key == JobPosting.dedup_key,
                               other.id != JobPosting.id,
                               exists().where(Application.job_posting_id == other.id)))
        .order_by(since.desc(), JobPosting.id))


async def outside_jobs(session: AsyncSession, user_id: uuid.UUID,
                       offered: dict[uuid.UUID, str], now: datetime) -> dict[uuid.UUID, str]:
    """Listed jobs that miss one of the user's rules: id -> apply URL, newest first. Like the
    offered ones, never two of the same role at a company or one already applied to."""
    taken = await auto_prepare.applied_titles(session)
    for company_id, title in await session.execute(
            select(JobPosting.company_id, JobPosting.title).where(JobPosting.id.in_(offered))):
        if company_id is not None:
            taken.add((company_id, normalize_title(title)))
    out: dict[uuid.UUID, str] = {}
    rows = await session.execute(listed_query(user_id, now).with_only_columns(
        JobPosting.id, JobPosting.company_id, JobPosting.title, JobPosting.apply_url,
        JobPosting.canonical_url))
    for job_id, company_id, title, apply_url, canonical_url in rows:
        if job_id in offered:
            continue
        if company_id is not None:
            key = (company_id, normalize_title(title))
            if key in taken:
                continue
            taken.add(key)
        out[job_id] = apply_url or canonical_url
    return out


async def _by_taste(session: AsyncSession, user_id: uuid.UUID,
                    jobs: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    """The jobs, best first once the user's likes and dislikes count, each with the traits
    it shares with jobs they liked."""
    likes = await taste.load_taste(session, user_id)
    if not likes.leans:
        return {j: [] for j in jobs}
    scores: dict[uuid.UUID, int] = {}
    reasons: dict[uuid.UUID, list[str]] = {}
    rows = await session.execute(
        select(JobPosting, Company.name, func.max(JobMatch.score))
        .outerjoin(JobMatch, JobMatch.job_posting_id == JobPosting.id)
        .outerjoin(Company, Company.id == JobPosting.company_id)
        .where(JobPosting.id.in_(jobs)).group_by(JobPosting.id, Company.name))
    for job, company, score in rows:
        shift, reasons[job.id] = likes.shift(taste.traits(job, company))
        scores[job.id] = (score or 0) + shift
    return {j: reasons[j] for j in sorted(jobs, key=lambda j: -scores.get(j, 0))
            if j in reasons}


async def describe(session: AsyncSession, user_id: uuid.UUID, jobs: dict[uuid.UUID, str],
                   now: datetime, limit: int = SHOWN) -> list[EasyMatch]:
    # One-tap jobs first; both groups keep their best-first order.
    reasons = await _by_taste(session, user_id, list(jobs))
    ordered = sorted(reasons, key=lambda j: by_hand_reason(jobs[j]) is not None)[:limit]
    liked = set(await session.scalars(select(UserJobState.job_posting_id).where(
        UserJobState.user_id == user_id, UserJobState.job_posting_id.in_(ordered),
        UserJobState.state == UserJobStateValue.SHORTLISTED)))
    rows = await session.execute(
        select(JobPosting, Company.name, JobMatch.score, JobMatch.explanation)
        .outerjoin(JobMatch, JobMatch.job_posting_id == JobPosting.id)
        .outerjoin(Company, Company.id == JobPosting.company_id)
        .where(JobPosting.id.in_(ordered)).order_by(JobMatch.created_at))
    found: dict[uuid.UUID, EasyMatch] = {}
    for job, company, score, why in rows:
        reason = by_hand_reason(jobs[job.id])
        why = why or {}  # not scored yet
        found[job.id] = EasyMatch(
            job_id=job.id, title=job.title, company=company, location=job.location,
            remote_type=job.remote_type, salary_min=job.salary_min, salary_max=job.salary_max,
            salary_currency=job.salary_currency, freshness=freshness_band(job.posted_at, now),
            score=score, matched=_skills(why.get("confirmed_matches")),
            not_shown=list(why.get("not_evidenced_in_profile") or []),
            one_tap=reason is None, by_hand_reason=reason, apply_url=jobs[job.id],
            liked=job.id in liked, like_reasons=reasons[job.id])
    return [found[j] for j in ordered if j in found]


def _stage(app: Application, pending: dict[str, ApprovalRequest],
           last: ApplicationEvent | None, unanswered: set[uuid.UUID],
           now: datetime) -> tuple[Stage, str | None] | None:
    """One plain stage for an application, or None when there is nothing to show."""
    quiet_for = now - (last.created_at if last else app.updated_at)
    evidence = last.evidence if last else {}
    # Queued by the user, and nothing has come back from the run since.
    asked = (last is not None and apps.REQUESTED in evidence and quiet_for < SILENT_AFTER
             and all(a.created_at < last.created_at for a in pending.values()))
    if app.status in SENT:
        recent = app.submitted_at is not None and now - app.submitted_at < RECENT
        return ("sent", None) if recent else None
    if app.status == S.SUBMISSION_UNCERTAIN:
        return "unconfirmed", "Sent, but the site showed no confirmation. Check your email."
    if app.status not in (*RESTARTABLE, S.PENDING_APPROVAL, S.READY_TO_SUBMIT, S.SUBMITTING):
        return None
    if app.status == S.SUBMITTING or asked or (app.locked_until and app.locked_until > now):
        return "working", None
    if app.status == S.PENDING_APPROVAL:
        return ("review", None) if "submission" in pending else ("documents", None)
    if app.status == S.READY_TO_SUBMIT:
        if "questions" in pending and app.id not in unanswered:
            return "stopped", "Your answers are saved. Try again to fill the form with them."
        if "questions" in pending:
            n = len(pending["questions"].payload_snapshot.get("questions", []))
            return "question", f"{n} question{'' if n == 1 else 's'} on the form need you"
        if "manual_action" in pending:
            return "by_hand", str(pending["manual_action"].payload_snapshot.get("detail") or "")
    if quiet_for > RECENT:
        return None
    if apps.STOPPED in evidence:
        return "stopped", str(evidence[apps.STOPPED])
    if app.status == S.READY_TO_SUBMIT:  # nobody is on it, e.g. an approval that expired
        return "stopped", "Not sent yet. Try again to fill the form afresh."
    if app.status == S.FAILED:
        return "stopped", str(evidence.get("error") or evidence.get("reason") or "It failed.")
    if quiet_for < SILENT_AFTER:
        return "working", None
    return "stopped", "It did not finish. Nothing was sent."


async def _items(session: AsyncSession, user_id: uuid.UUID, now: datetime,
                 app_id: uuid.UUID | None = None) -> list[EasyItem]:
    query = (select(Application, JobPosting.title, Company.name, JobPosting.apply_url)
             .join(JobPosting, JobPosting.id == Application.job_posting_id)
             .outerjoin(Company, Company.id == JobPosting.company_id)
             .where(Application.user_id == user_id)
             .order_by(Application.updated_at.desc()))
    query = query.where(Application.id == app_id) if app_id else query.where(
        (Application.updated_at >= now - RECENT) | (Application.submitted_at >= now - RECENT)
        | apps.needs_you_clause()).limit(200)
    rows = (await session.execute(query)).all()
    ids = [app.id for app, *_ in rows]
    pending: dict[uuid.UUID, dict[str, ApprovalRequest]] = {}
    for a in await session.scalars(select(ApprovalRequest).where(
            ApprovalRequest.application_id.in_(ids),
            ApprovalRequest.status == ApprovalStatus.PENDING)):
        if a.application_id is not None:
            pending.setdefault(a.application_id, {})[a.kind] = a
    # Oldest first, so the newest event of each application is the one that stays.
    last = {e.application_id: e for e in await session.scalars(
        select(ApplicationEvent).where(ApplicationEvent.application_id.in_(ids))
        .order_by(ApplicationEvent.created_at, ApplicationEvent.id))}
    unanswered = {a.id for q in await answer_profile.inbox(session, user_id)
                  for a in q.applications}
    out = []
    for app, title, company, apply_url in rows:
        found = _stage(app, pending.get(app.id, {}), last.get(app.id), unanswered, now)
        if found is None:
            continue
        stage, detail = found
        out.append(EasyItem(
            application_id=app.id, job_id=app.job_posting_id, title=title, company=company,
            stage=stage, detail=detail, url=apply_url if stage == "by_hand" else None,
            can_retry=stage == "stopped" and (app.status in RESTARTABLE
                                              or app.status == S.READY_TO_SUBMIT),
            updated_at=app.updated_at))
    return out


async def overview(session: AsyncSession, user_id: uuid.UUID,
                   now: datetime | None = None) -> EasyApplyOut:
    now = now or datetime.now(UTC)
    prefs = await _prefs(session, user_id)
    jobs = await offered_jobs(session, prefs, now)
    matches = await describe(session, user_id, jobs, now)
    verified = await session.scalar(select(func.count()).select_from(ProfileFact).where(
        ProfileFact.user_id == user_id, ProfileFact.status == FactStatus.VERIFIED))
    return EasyApplyOut(
        mode=prefs.automation_mode, paused=prefs.automation_paused,
        sends_unseen=(prefs.automation_mode == AutomationMode.AUTONOMOUS
                      and prefs.auto_approve_documents),
        has_verified_facts=bool(verified),
        live_submission_enabled=get_settings().live_submission_enabled,
        used_today=await auto_prepare.used_today(session, now),
        daily_limit=prefs.daily_application_limit, matches=matches,
        more_matches=len(jobs) - len(matches), cover_letter_tone=prefs.cover_letter_tone,
        items=await _items(session, user_id, now))


def _check_switches(prefs: UserPreferences) -> None:
    if prefs.automation_paused:
        raise ConflictError("Automation is paused. Resume it to apply.")
    if prefs.automation_mode == AutomationMode.RESEARCH_ONLY:
        raise ConflictError("Turn on assisted applications first: research-only mode never "
                            "opens an application form.")


async def claim(session: AsyncSession, user_id: uuid.UUID, job_ids: Sequence[uuid.UUID],
                now: datetime | None = None, *,
                review_first: Sequence[uuid.UUID] = ()) -> EasyApplyStarted:
    """Accept the jobs that may start now, creating their applications, and say why not for
    the rest. The caller commits, then queues one run per accepted job.

    A listed job outside the user's rules may be applied to when they pick it themselves, but
    it always waits for Send: the rules say what may go out unseen. So do the jobs in
    `review_first`, and any application that was promised a check before."""
    now = now or datetime.now(UTC)
    prefs = await _prefs(session, user_id)
    _check_switches(prefs)
    # One claim per user at a time, so two quick taps cannot both take the last slot.
    await session.execute(select(func.pg_advisory_xact_lock(
        func.hashtext(f"easy-apply:{user_id}"))))
    offered = await offered_jobs(session, prefs, now)
    listed: dict[uuid.UUID, str] = {}
    if any(j not in offered for j in job_ids):
        listed = await outside_jobs(session, user_id, offered, now)
    slots = prefs.daily_application_limit - await auto_prepare.used_today(session, now)
    out = EasyApplyStarted(started=[], skipped=[])

    def skip(job_id: uuid.UUID, reason: str) -> None:
        out.skipped.append(Skipped(job_id=job_id, reason=reason))

    for job_id in dict.fromkeys(job_ids):
        item = None
        app = await session.scalar(select(Application).where(
            Application.user_id == user_id, Application.job_posting_id == job_id))
        if app is not None:
            item = next(iter(await _items(session, user_id, now, app.id)), None)
            if item is None or not item.can_retry:
                skip(job_id, "You already have an application for this job.")
                continue
            job = await session.get(JobPosting, job_id)
            url = (job.apply_url if job else None) or ""
        elif job_id in offered:
            url = offered[job_id]
        elif job_id in listed:
            url = listed[job_id]
        else:
            skip(job_id, "This job is no longer available, or you already applied to the "
                         "same role.")
            continue
        reason = by_hand_reason(url)
        if reason:
            skip(job_id, reason)
        elif slots <= 0:
            skip(job_id, f"Today's limit of {prefs.daily_application_limit} applications is "
                         "used up.")
        else:
            slots -= 1
            app = app or await apps.get_or_create(session, user_id, job_id, "user")
            check = (job_id in review_first or (item is None and job_id in listed)
                     or await apps.promised(session, app.id, apps.CHECK_FIRST,
                                            apps.CHECK_DOCUMENTS))
            apps.note(session, app, "user", {apps.REQUESTED: "easy apply",
                                             **({apps.CHECK_FIRST: True} if check else {})})
            await session.flush()
            out.started.append(job_id)
            if check:
                out.review_first.append(job_id)
    return out


async def claim_send(session: AsyncSession, user_id: uuid.UUID, app_id: uuid.UUID,
                     preview_hash: str) -> None:
    """The user read this exact preview and pressed Send."""
    app = await session.scalar(select(Application).where(
        Application.id == app_id, Application.user_id == user_id).with_for_update())
    if app is None:
        raise NotFoundError("Application not found")
    _check_switches(await _prefs(session, user_id))
    now = datetime.now(UTC)
    item = next(iter(await _items(session, user_id, now, app_id)), None)
    if item is not None and item.stage == "working":
        raise ConflictError("This application is already being sent")
    approval = await session.scalar(select(ApprovalRequest).where(
        ApprovalRequest.application_id == app_id, ApprovalRequest.kind == "submission",
        ApprovalRequest.status == ApprovalStatus.PENDING))
    if app.status != S.PENDING_APPROVAL or approval is None:
        raise ConflictError("This application is not waiting to be sent")
    if approval.snapshot_hash != preview_hash:
        raise ConflictError("The form changed since you opened it. Check it again.")
    apps.note(session, app, "user", {apps.REQUESTED: "send"})


async def applied_by_hand(session: AsyncSession, user_id: uuid.UUID,
                          job_id: uuid.UUID) -> Application:
    if await session.get(UserJobState, (user_id, job_id)) is None:
        raise NotFoundError("Job not found")
    app = await apps.get_or_create(session, user_id, job_id, "user")
    await session.flush()
    owner = f"user:{user_id}"
    if not await apps.acquire_lock(session, app.id, owner):
        raise ConflictError("The agents are working on this application. Try again shortly.")
    await apps.mark_applied_manually(session, app, {"via": "dashboard"})
    await apps.drop_pending_requests(session, app.id)
    await apps.release_lock(session, app.id, owner)
    return app


async def skip(session: AsyncSession, user_id: uuid.UUID, app_id: uuid.UUID) -> Application:
    """The user does not want this one: close its open requests; nothing is sent."""
    app = await apps.get(session, user_id, app_id)
    owner = f"skip:{user_id}"
    if not await apps.acquire_lock(session, app.id, owner):
        raise ConflictError("This application is being processed; try again shortly")
    await session.refresh(app)
    if app.status in SENT or app.status in (S.SUBMITTING, S.SUBMISSION_UNCERTAIN):
        raise ConflictError("This application was already sent")
    end = S.CLOSED if app.status == S.FAILED else S.WITHDRAWN
    await apps.transition(session, app, end, "user", {"reason": "skipped"})
    await apps.drop_pending_requests(session, app.id)
    await apps.release_lock(session, app.id, owner)
    return app
