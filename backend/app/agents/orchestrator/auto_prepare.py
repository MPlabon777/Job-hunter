"""Which new matches a scheduled run may prepare applications for, on its own.

Off by default. It runs only when the user turned on "auto-prepare", in assisted or
autonomous mode, with automation not paused. It picks the best-scoring active jobs at or
above the user's minimum score that have no application yet and that the user did not
dismiss, capped by the per-run maximum and by what is left of today's application limit.

Preparing means tailoring documents (and, in assisted mode, stopping for approval). Whether
anything is then submitted is decided later by the orchestrator under the user's mode.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import AutomationMode, JobStatus, UserJobStateValue
from app.db.models import Application, JobMatch, JobPosting, UserJobState, UserPreferences
from app.db.session import set_session_user

LOOKBACK = timedelta(days=2)


async def candidates(session: AsyncSession, user_id: uuid.UUID, *,
                     now: datetime | None = None) -> list[uuid.UUID]:
    await set_session_user(session, user_id)
    now = now or datetime.now(UTC)
    prefs = await session.get(UserPreferences, user_id)
    if (prefs is None or not prefs.auto_prepare_applications or prefs.automation_paused
            or prefs.automation_mode == AutomationMode.RESEARCH_ONLY):
        return []
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    started_today = await session.scalar(select(func.count()).select_from(Application).where(
        Application.created_at >= day_start)) or 0
    budget = min(prefs.max_auto_prepare_per_run, prefs.daily_application_limit - started_today)
    if budget <= 0:
        return []
    rows = await session.scalars(
        select(JobMatch.job_posting_id)
        .join(JobPosting, JobPosting.id == JobMatch.job_posting_id)
        .where(JobMatch.hard_filter_passed.is_(True),
               JobMatch.score >= prefs.min_match_score,
               JobMatch.created_at >= now - LOOKBACK,
               JobPosting.status == JobStatus.ACTIVE,
               JobPosting.apply_url.is_not(None),
               ~exists().where(Application.job_posting_id == JobMatch.job_posting_id),
               ~exists().where(UserJobState.job_posting_id == JobMatch.job_posting_id,
                               UserJobState.state.in_((UserJobStateValue.DISMISSED,
                                                       UserJobStateValue.EXCLUDED))))
        .group_by(JobMatch.job_posting_id)
        .order_by(func.max(JobMatch.score).desc())
        .limit(budget))
    return list(rows)
