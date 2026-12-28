"""One discovery run for one user: read every enabled source, store, dedup, mark relevance.

This is the Job Search agent's deterministic core. It records an `agent_runs` row with a
summary so the dashboard can show what happened and why.
"""

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
from app.core.logging import get_logger
from app.db.enums import TaskStatus, UserJobStateValue
from app.db.models import AgentLog, AgentRun, Company, UserJobState, UserPreferences, UserWatchlist
from app.db.session import set_session_user
from app.services import jobs as job_store
from app.sources.base import CompanyRef, JobSourceAdapter, SearchQuery, SourceResult
from app.sources.mock import mock_company_refs
from app.sources.normalize import normalize_company, title_matches
from app.sources.titles import expand_titles

log = get_logger(__name__)
ATS_SOURCES = {"greenhouse", "lever", "ashby", "smartrecruiters", "workable"}
# Matching jobs stay on the user's list this long after they were posted. The autopilot keeps to
# the user's own, shorter window (auto_prepare.match_query); older ones are only for browsing.
SHOWN_FOR = timedelta(days=30)


class DiscoverySummary(BaseModel):
    run_id: uuid.UUID
    status: str
    titles_searched: list[str] = Field(default_factory=list)
    sources: dict[str, dict[str, int]] = Field(default_factory=dict)
    jobs_seen: int = 0
    jobs_new: int = 0
    duplicates: int = 0
    jobs_closed: int = 0
    relevant_new_for_user: int = 0
    relevant_job_ids: list[uuid.UUID] = Field(default_factory=list)
    skipped_reasons: dict[str, int] = Field(default_factory=dict)
    invalid_boards: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


async def _watchlist(session: AsyncSession, user_id: uuid.UUID) -> dict[str, list[Company]]:
    rows = await session.scalars(
        select(Company)
        .join(UserWatchlist, UserWatchlist.company_id == Company.id)
        .where(UserWatchlist.user_id == user_id, Company.board_status != "invalid")
    )
    by_ats: dict[str, list[Company]] = defaultdict(list)
    for company in rows:
        if company.ats_type and company.ats_board_token:
            by_ats[company.ats_type].append(company)
    return by_ats


async def run_discovery(
    session: AsyncSession,
    user_id: uuid.UUID,
    adapters: dict[str, JobSourceAdapter],
    *,
    now: datetime | None = None,
    trigger: str = "manual",
) -> DiscoverySummary:
    await set_session_user(session, user_id)
    now = now or datetime.now(UTC)
    run = AgentRun(id=uuid7(), user_id=user_id, agent="search", status=TaskStatus.RUNNING,
                   started_at=now)
    session.add(run)
    await session.commit()  # so the page can show that a search is running
    summary = DiscoverySummary(run_id=run.id, status="running")

    prefs = await session.get(UserPreferences, user_id)
    if prefs is None:
        raise LookupError("User preferences missing")
    if prefs.automation_paused and trigger == "scheduled":
        return await _finish(session, run, summary, "skipped_paused", now)
    titles = expand_titles(prefs.target_titles + prefs.related_titles)
    if not titles:
        summary.errors.append("Add at least one target job title in preferences")
        return await _finish(session, run, summary, "needs_preferences", now)
    summary.titles_searched = titles

    watch = await _watchlist(session, user_id)
    excluded = {normalize_company(c) for c in prefs.excluded_companies}
    cutoff = now - timedelta(days=prefs.freshness_days)

    for kind, adapter in adapters.items():
        companies = watch.get(kind, []) if kind in ATS_SOURCES else []
        if kind in ATS_SOURCES and not companies:
            continue
        refs = [CompanyRef(name=c.name, board_token=c.ats_board_token or "") for c in companies]
        if kind == "mock":
            refs = mock_company_refs()
        query = SearchQuery(titles=titles, locations=prefs.locations,
                            freshness_days=prefs.freshness_days, companies=refs)
        try:
            result: SourceResult = await adapter.search(query)
        except Exception as exc:  # one broken source must not stop the others
            log.warning("discovery.source_failed", source=kind, error=type(exc).__name__)
            summary.errors.append(f"{kind}: {type(exc).__name__}")
            continue
        stats = await _store(session, user_id, kind, result, titles, excluded, cutoff, now,
                             summary)
        summary.sources[kind] = stats
        for token in result.invalid_boards:
            for company in companies:
                if company.ats_board_token == token:
                    company.board_status = "invalid"
                    company.board_checked_at = now
            summary.invalid_boards.append(f"{kind}:{token}")
        for company in companies:
            if company.ats_board_token in result.complete_boards:
                company.board_status, company.board_checked_at = "ok", now
        summary.errors.extend(result.errors)

    status = "succeeded" if not summary.errors else "succeeded_with_errors"
    return await _finish(session, run, summary, status, now)


async def _store(
    session: AsyncSession,
    user_id: uuid.UUID,
    kind: str,
    result: SourceResult,
    titles: list[str],
    excluded: set[str],
    cutoff: datetime,
    now: datetime,
    summary: DiscoverySummary,
) -> dict[str, int]:
    source = await job_store.get_source(session, kind)
    stats = {"seen": 0, "new": 0, "duplicates": 0, "relevant": 0, "older": 0, "closed": 0}
    complete_company_ids: list[uuid.UUID] = []
    for job in result.jobs:
        outcome = await job_store.upsert_job(session, job, source, now)
        stats["seen"] += 1
        stats["new"] += int(outcome.created)
        stats["duplicates"] += int(outcome.duplicate)
        if job.complete_feed and job.company_board_token in result.complete_boards:
            complete_company_ids.append(outcome.posting.company_id)  # type: ignore[arg-type]

        reason = None
        if outcome.duplicate:
            reason = "duplicate"
        elif not title_matches(job.title, titles):
            reason = "title_not_targeted"
        elif normalize_company(job.company_name) in excluded:
            reason = "company_excluded"
        elif job.posted_at is not None and job.posted_at < now - SHOWN_FOR:
            reason = "too_old_to_show"
        if reason:
            summary.skipped_reasons[reason] = summary.skipped_reasons.get(reason, 0) + 1
            continue
        state = await session.get(UserJobState, (user_id, outcome.posting.id))
        if state is None:
            session.add(UserJobState(user_id=user_id, job_posting_id=outcome.posting.id,
                                     state=UserJobStateValue.NEW))
            if job.posted_at is not None and job.posted_at < cutoff:
                stats["older"] += 1
            else:
                stats["relevant"] += 1
                summary.relevant_job_ids.append(outcome.posting.id)
    stats["closed"] = await job_store.close_missing(
        session, source, list(set(complete_company_ids)), now
    )
    summary.jobs_seen += stats["seen"]
    summary.jobs_new += stats["new"]
    summary.duplicates += stats["duplicates"]
    summary.jobs_closed += stats["closed"]
    summary.relevant_new_for_user += stats["relevant"]
    return stats


async def _finish(
    session: AsyncSession, run: AgentRun, summary: DiscoverySummary, status: str, now: datetime
) -> DiscoverySummary:
    summary.status = status
    run.status = TaskStatus.FAILED if status == "failed" else TaskStatus.SUCCEEDED
    run.finished_at = datetime.now(UTC)
    run.summary = summary.model_dump(mode="json")
    session.add(AgentLog(id=uuid7(), user_id=run.user_id, run_id=run.id, level="info",
                         message=f"Discovery {status}: {summary.relevant_new_for_user} new "
                                 f"matching jobs from {summary.jobs_seen} seen",
                         data={"skipped": summary.skipped_reasons}))
    await session.flush()
    return summary
