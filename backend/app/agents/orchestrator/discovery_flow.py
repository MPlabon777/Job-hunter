"""Discovery followed by scoring: the Job Search agent's new jobs go straight to the
Filtering agent, so the dashboard shows scored matches without a manual step."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import exists, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.filtering import agent as filtering_agent
from app.db.enums import TaskStatus
from app.db.models import AgentRun, JobMatch, JobPosting, UserPreferences
from app.llm.provider import LLMProvider
from app.services.discovery import DiscoverySummary, run_discovery
from app.services.easy_apply import listed_query
from app.services.notifications import notify
from app.sources.base import JobSourceAdapter

SCORE_BATCH = 200


async def discover_and_score(
    session: AsyncSession, user_id: uuid.UUID, adapters: dict[str, JobSourceAdapter],
    llm: LLMProvider, *, trigger: str,
) -> DiscoverySummary:
    summary = await run_discovery(session, user_id, adapters, trigger=trigger)
    # Saved now, but not finished until the jobs are scored: the page waits for that.
    this_run = update(AgentRun).where(AgentRun.id == summary.run_id)
    await session.execute(this_run.values(status=TaskStatus.RUNNING))
    await session.commit()
    try:
        await _score(session, user_id, summary, llm)
    finally:
        await session.rollback()  # nothing to undo unless scoring failed
        await session.execute(this_run.values(status=TaskStatus.SUCCEEDED,
                                              finished_at=datetime.now(UTC)))
        await session.commit()
    return summary


async def _score(session: AsyncSession, user_id: uuid.UUID, summary: DiscoverySummary,
                 llm: LLMProvider) -> None:
    if summary.relevant_job_ids:
        scored = await filtering_agent.run(session, filtering_agent.FilteringInput(
            user_id=user_id, job_ids=summary.relevant_job_ids[:SCORE_BATCH]), llm)
        prefs = await session.get(UserPreferences, user_id)
        threshold = prefs.min_match_score if prefs else 60
        good = sum(1 for s in scored.results.values() if s is not None and s >= threshold)
        if good:
            notify(session, user_id, "new_matches",
                   f"{good} new matching job{'s' if good != 1 else ''}",
                   f"Scored {threshold} or higher in the latest search.", "/")
        await session.commit()
    # Jobs past the user's date limit are only listed to browse, so the rules alone score them.
    # This also catches any job an earlier run left without a score.
    unscored = list(await session.scalars(
        listed_query(user_id, datetime.now(UTC))
        .where(~exists().where(JobMatch.job_posting_id == JobPosting.id,
                               JobMatch.user_id == user_id))
        .with_only_columns(JobPosting.id).limit(SCORE_BATCH)))
    if unscored:
        await filtering_agent.run(session, filtering_agent.FilteringInput(
            user_id=user_id, job_ids=unscored, use_llm=False), llm)
        await session.commit()
