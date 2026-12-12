"""Discovery followed by scoring: the Job Search agent's new jobs go straight to the
Filtering agent, so the dashboard shows scored matches without a manual step."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.filtering import agent as filtering_agent
from app.llm.provider import LLMProvider
from app.services.discovery import DiscoverySummary, run_discovery
from app.sources.base import JobSourceAdapter

SCORE_BATCH = 200


async def discover_and_score(
    session: AsyncSession, user_id: uuid.UUID, adapters: dict[str, JobSourceAdapter],
    llm: LLMProvider, *, trigger: str,
) -> DiscoverySummary:
    summary = await run_discovery(session, user_id, adapters, trigger=trigger)
    await session.commit()
    if summary.relevant_job_ids:
        await filtering_agent.run(session, filtering_agent.FilteringInput(
            user_id=user_id, job_ids=summary.relevant_job_ids[:SCORE_BATCH]), llm)
        await session.commit()
    return summary
