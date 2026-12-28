"""The job list on the home page: everything open that was found for the user.

Jobs inside the user's rules come first and are exactly the ones Easy apply offers. The others
are listed too, newest first, each with the rules it misses, so an empty day still shows what is
out there and why the autopilot leaves it alone. They can be applied to by hand; the application
then always waits for the user's Send (services/easy_apply.claim).
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.filtering import agent as filtering_agent
from app.agents.orchestrator.pick_rules import in_united_states, title_excluded
from app.core.errors import NotFoundError
from app.core.ids import uuid7
from app.db.enums import TaskStatus
from app.db.models import AgentRun, JobMatch, JobPosting, JobSource, ProfileFact, UserPreferences
from app.llm.provider import LLMProvider
from app.schemas.easy_apply import FeedJob, FeedOut, LastSearch
from app.services import easy_apply
from app.services.discovery import SHOWN_FOR

SHOWN = 300
RESCORED = 500
RESCORE = "rescore"
RUNNING_FOR = timedelta(minutes=15)  # a search still "running" after this has died


def missed_rules(job: JobPosting, match: JobMatch | None, prefs: UserPreferences,
                 now: datetime) -> list[str]:
    """Which of the user's rules this job misses, in words they can act on."""
    out: list[str] = []
    if job.posted_at is not None:
        if job.posted_at < now - timedelta(days=prefs.freshness_days):
            days = (now - job.posted_at).days
            out.append(f"Posted {days} day{'' if days == 1 else 's'} ago, your limit is "
                       f"{prefs.freshness_days}")
    elif prefs.require_posting_date:
        out.append("The posting has no date")
    elif job.discovered_at < now - timedelta(days=prefs.freshness_days):
        out.append(f"Found more than {prefs.freshness_days} days ago")
    if prefs.us_jobs_only and not in_united_states(job.location):
        out.append("The location does not say it is in the US")
    if title_excluded(job.title, prefs.excluded_title_words):
        out.append("The title has a word you skip")
    if match is None:
        out.append("Not scored yet")
    elif not match.hard_filter_passed:
        out.extend(match.rejection_reasons)
    elif (match.score or 0) < prefs.min_match_score:
        out.append(f"Match score {match.score or 0}, your minimum is {prefs.min_match_score}")
    return out


async def _last_search(session: AsyncSession, user_id: uuid.UUID,
                       now: datetime) -> LastSearch | None:
    run = await session.scalar(
        select(AgentRun).where(AgentRun.user_id == user_id, AgentRun.agent == "search")
        .order_by(AgentRun.started_at.desc()).limit(1))
    if run is None:
        return None
    found = run.summary or {}
    return LastSearch(
        at=run.finished_at or run.started_at,
        running=run.status == TaskStatus.RUNNING and run.started_at > now - RUNNING_FOR,
        seen=found.get("jobs_seen", 0), new=found.get("relevant_new_for_user", 0),
        errors=len(found.get("errors", [])))


async def refresh_scores(session: AsyncSession, user_id: uuid.UUID, llm: LLMProvider,
                         now: datetime | None = None) -> bool:
    """Score the listed jobs again when the profile or preferences changed since they were
    last scored, so the page never argues with what the user just told it. Rules only: it runs
    while they wait. Returns whether anything was scored; the caller commits."""
    now = now or datetime.now(UTC)
    last = await _last_search(session, user_id, now)
    if last is not None and last.running:
        return False  # the search scores what it finds
    facts = await session.scalar(select(func.max(ProfileFact.updated_at)).where(
        ProfileFact.user_id == user_id))
    rules = await session.scalar(select(UserPreferences.updated_at).where(
        UserPreferences.user_id == user_id))
    changed = max(filter(None, (facts, rules)), default=None)
    done = await session.scalar(select(func.max(AgentRun.started_at)).where(
        AgentRun.user_id == user_id, AgentRun.agent == RESCORE))
    everything = changed is not None and (done is None or done < changed)
    query = easy_apply.listed_query(user_id, now)
    if not everything:
        query = query.where(~exists().where(JobMatch.job_posting_id == JobPosting.id,
                                            JobMatch.user_id == user_id))
    ids = list(await session.scalars(
        query.with_only_columns(JobPosting.id).limit(RESCORED)))
    if not ids and not everything:
        return False
    # Two open tabs must not do the same work at once.
    if not await session.scalar(select(func.pg_try_advisory_xact_lock(
            func.hashtext(f"rescore:{user_id}")))):
        return False
    session.add(AgentRun(id=uuid7(), user_id=user_id, agent=RESCORE, started_at=now,
                         finished_at=now, status=TaskStatus.SUCCEEDED,
                         summary={"jobs": len(ids)}))
    if ids:
        await filtering_agent.run(session, filtering_agent.FilteringInput(
            user_id=user_id, job_ids=ids, use_llm=False,
            keep_reviewed=done is not None and (facts is None or facts <= done)), llm)
    return True


async def jobs(session: AsyncSession, user_id: uuid.UUID, now: datetime | None = None, *,
               company_id: uuid.UUID | None = None, hidden: bool = False) -> FeedOut:
    now = now or datetime.now(UTC)
    prefs = await session.get(UserPreferences, user_id)
    if prefs is None:
        raise NotFoundError("Preferences not found")
    if hidden:
        inside: dict[uuid.UUID, str] = {}
        outside = {job.id: job.apply_url or job.canonical_url for job in await session.scalars(
            easy_apply.listed_query(user_id, now, hidden=True).limit(SHOWN))}
    else:
        inside = await easy_apply.offered_jobs(session, prefs, now)
        outside = await easy_apply.outside_jobs(session, user_id, inside, now)
    if company_id is not None:
        at_company = set(await session.scalars(select(JobPosting.id).where(
            JobPosting.company_id == company_id, JobPosting.id.in_([*inside, *outside]))))
        inside = {j: url for j, url in inside.items() if j in at_company}
        outside = {j: url for j, url in outside.items() if j in at_company}
    # The best inside the rules first, then the newest of the rest.
    first = await easy_apply.describe(session, user_id, inside, now, SHOWN)
    rest = dict(list(outside.items())[:SHOWN - len(first)])
    by_id = {m.job_id: m for m in await easy_apply.describe(session, user_id, rest, now, SHOWN)}
    listed = [*first, *(by_id[j] for j in rest if j in by_id)]
    ids = [m.job_id for m in listed]
    extra = {job.id: (job, kind) for job, kind in await session.execute(
        select(JobPosting, JobSource.kind).join(JobSource, JobSource.id == JobPosting.source_id)
        .where(JobPosting.id.in_(ids)))}
    match = {m.job_posting_id: m for m in await session.scalars(
        select(JobMatch).where(JobMatch.user_id == user_id, JobMatch.job_posting_id.in_(ids))
        .order_by(JobMatch.created_at))}  # the newest score of each job stays
    out = []
    for m in listed:
        job, kind = extra[m.job_id]
        out.append(FeedJob(
            **m.model_dump(), posted_at=job.posted_at, discovered_at=job.discovered_at,
            employment_type=job.employment_type, company_id=job.company_id, source=kind,
            attribution="Jobs by Adzuna" if kind == "adzuna" else None,
            outside=[] if m.job_id in inside or hidden
            else missed_rules(job, match.get(m.job_id), prefs, now) or ["Outside your rules"]))
    return FeedOut(
        jobs=out, more=len(inside) + len(outside) - len(out), shown_for_days=SHOWN_FOR.days,
        titles=prefs.target_titles, last_search=await _last_search(session, user_id, now))
