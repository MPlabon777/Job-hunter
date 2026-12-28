"""Which new matches a scheduled run may prepare applications for, on its own.

Off by default. It runs only when the user turned on "auto-prepare", in assisted or
autonomous mode, with automation not paused. Every scheduled discovery run tops the day up
towards the user's daily application limit, which acts as both the daily target and the cap:

* Budget: the daily limit minus what today already used, meaning applications submitted
  today, applications that reached a later step today (waiting for approval, ready,
  submitting, unconfirmed) and ones being prepared right now. A run that stops early (closed
  posting, low score, unsupported form, a CAPTCHA or question handed to the user) does not
  use up the day, and nothing left waiting from an earlier day blocks today, so later runs
  pick other jobs until the target is reached. Days are UTC days.
  The per-run maximum spreads the work over the day.
* Recent only: the posting was published within the user's freshness window (or, when the
  source gives no date, was first seen within it). Newest postings win ties on score.
* Never the same job twice: a job is skipped when it already has an application, when it
  is a cross-source duplicate of another posting, when an equivalent posting (same company,
  title and location, e.g. a repost under a new id) has an application, or when the user
  already has an application for the same title at the same company. Dismissed and
  excluded jobs are skipped too.
* Strict rules, when the user turned them on (pick_rules.py): US locations only, a real
  posting date required (no first-seen fallback), and title words to rule out.
* Autonomous mode only picks jobs whose application form it can fill and submit without
  the user signing in (not Workday, Taleo or account-only iCIMS sites), whose form has been
  checked on a live site, and whose site this server may submit to (live submission on).

Preparing means tailoring documents (and, in assisted mode, stopping for approval). Whether
anything is then submitted is decided later by the orchestrator under the user's mode, and
the Application agent re-checks the daily limit at the moment of submission.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import Select, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.agents.application.agent import host_allowed
from app.agents.orchestrator.pick_rules import in_united_states, title_excluded
from app.automation.adapters.registry import can_submit_unattended
from app.db.enums import ApplicationStatus as S
from app.db.enums import ApprovalStatus, AutomationMode, JobStatus, UserJobStateValue
from app.db.models import (
    Application,
    ApplicationEvent,
    ApprovalRequest,
    JobMatch,
    JobPosting,
    UserJobState,
    UserPreferences,
)
from app.db.session import set_session_user
from app.sources.normalize import normalize_title

# Applications still on their way to being submitted: they count against the day on which
# they entered that status.
IN_FLIGHT = (S.PENDING_APPROVAL, S.READY_TO_SUBMIT, S.SUBMITTING, S.SUBMISSION_UNCERTAIN)
# Statuses an application passes through while the orchestrator prepares it. One created
# within this window is treated as in progress, so overlapping runs do not over-prepare.
PREPARING = (S.DISCOVERED, S.SHORTLISTED, S.ANALYZED, S.MATERIALS_PREPARED)
PREPARING_WINDOW = timedelta(hours=1)
# How many ranked rows to read per slot in the budget, to leave room for the checks that
# run in Python (same title at the same company, supported adapter).
OVERFETCH = 5


async def used_today(session: AsyncSession, now: datetime) -> int:
    """Applications that count against today's limit (row-level security scopes the user)."""
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    entered_today = exists().where(ApplicationEvent.application_id == Application.id,
                                   ApplicationEvent.to_status == Application.status,
                                   ApplicationEvent.created_at >= day_start)
    # Stopped for the user (CAPTCHA, sign-in, unanswered questions): it is the user's turn,
    # so it does not hold a slot the autopilot could fill with another job.
    handed_to_user = exists().where(ApprovalRequest.application_id == Application.id,
                                    ApprovalRequest.kind.in_(("manual_action", "questions")),
                                    ApprovalRequest.status == ApprovalStatus.PENDING)
    return await session.scalar(select(func.count()).select_from(Application).where(or_(
        Application.submitted_at >= day_start,
        and_(Application.status.in_(IN_FLIGHT), entered_today,
             ~and_(Application.status == S.READY_TO_SUBMIT, handed_to_user)),
        and_(Application.status.in_(PREPARING),
             Application.created_at >= now - PREPARING_WINDOW)))) or 0


async def applied_titles(session: AsyncSession) -> set[tuple[uuid.UUID, str]]:
    """(company, normalized title) of every job the user already has an application for."""
    rows = await session.execute(
        select(JobPosting.company_id, JobPosting.title)
        .join(Application, Application.job_posting_id == JobPosting.id)
        .where(JobPosting.company_id.is_not(None)))
    return {(company_id, normalize_title(title)) for company_id, title in rows
            if company_id is not None}


def match_query(
    prefs: UserPreferences, now: datetime,
) -> Select[uuid.UUID, uuid.UUID | None, str, str | None, str | None]:
    """Fresh jobs that pass the user's rules and score, best first, with no application for
    them or an equivalent posting yet. Shared by scheduled runs and the Easy apply list, so
    both always offer the same jobs (row-level security scopes the user)."""
    fresh_since = now - timedelta(days=prefs.freshness_days)
    published = (JobPosting.posted_at if prefs.require_posting_date
                 else func.coalesce(JobPosting.posted_at, JobPosting.discovered_at))
    other = aliased(JobPosting)
    return (
        select(JobPosting.id, JobPosting.company_id, JobPosting.title, JobPosting.apply_url,
               JobPosting.location)
        .join(JobMatch, JobMatch.job_posting_id == JobPosting.id)
        .where(JobMatch.hard_filter_passed.is_(True),
               JobMatch.score >= prefs.min_match_score,
               JobPosting.status == JobStatus.ACTIVE,
               JobPosting.apply_url.is_not(None),
               JobPosting.duplicate_of_id.is_(None),
               published >= fresh_since,
               ~exists().where(Application.job_posting_id == JobPosting.id),
               # An equivalent posting (repost, or the same job on another source).
               ~exists().where(other.dedup_key == JobPosting.dedup_key,
                               other.id != JobPosting.id,
                               exists().where(Application.job_posting_id == other.id)),
               ~exists().where(UserJobState.job_posting_id == JobPosting.id,
                               UserJobState.state.in_((UserJobStateValue.DISMISSED,
                                                       UserJobStateValue.EXCLUDED))))
        .group_by(JobPosting.id)
        .order_by(func.max(JobMatch.score).desc(),
                  func.coalesce(JobPosting.posted_at, JobPosting.discovered_at).desc()))


async def candidates(session: AsyncSession, user_id: uuid.UUID, *,
                     now: datetime | None = None) -> list[uuid.UUID]:
    await set_session_user(session, user_id)
    now = now or datetime.now(UTC)
    prefs = await session.get(UserPreferences, user_id)
    if (prefs is None or not prefs.auto_prepare_applications or prefs.automation_paused
            or prefs.automation_mode == AutomationMode.RESEARCH_ONLY):
        return []
    budget = min(prefs.max_auto_prepare_per_run,
                 prefs.daily_application_limit - await used_today(session, now))
    if budget <= 0:
        return []

    rows = await session.execute(match_query(prefs, now).limit(budget * OVERFETCH))

    applied = await applied_titles(session)
    autonomous = prefs.automation_mode == AutomationMode.AUTONOMOUS
    chosen: list[uuid.UUID] = []
    for job_id, company_id, title, apply_url, location in rows:
        if prefs.us_jobs_only and not in_united_states(location):
            continue
        if title_excluded(title, prefs.excluded_title_words):
            continue
        key = (company_id, normalize_title(title)) if company_id is not None else None
        if key is not None and key in applied:
            continue  # same role at the same company, already applied or on its way
        if autonomous and not (can_submit_unattended(apply_url or "")
                               and host_allowed(apply_url or "")):
            continue
        chosen.append(job_id)
        if key is not None:
            applied.add(key)  # and never two of the same role in one run
        if len(chosen) == budget:
            break
    return chosen
