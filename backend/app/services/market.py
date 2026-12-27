"""Pay and companies, worked out from the job postings this installation has collected."""

import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from statistics import median, quantiles

from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import EmploymentType, JobStatus, UserJobStateValue
from app.db.models import Company, JobMatch, JobPosting, UserJobState, UserWatchlist
from app.sources.normalize import normalize_title
from app.sources.titles import LEVEL_WORDS

PAY_WINDOW = timedelta(days=90)
MIN_POSTINGS = 3
MIN_YEARLY = 10_000  # below this a figure is an hourly or monthly rate, not yearly pay


class PayRange(BaseModel):
    title: str
    postings: int
    median: int
    low: int  # the middle half of postings pay between low and high
    high: int


class SalariesOut(BaseModel):
    currency: str
    days: int
    postings: int
    overall: PayRange | None
    titles: list[PayRange]


class CompanyOut(BaseModel):
    id: uuid.UUID
    name: str
    open_jobs: int
    best_score: int | None
    median_pay: int | None
    followed: bool
    can_follow: bool  # we know its public job board


def _core(title: str) -> str:
    return " ".join(w for w in normalize_title(title).split() if w not in LEVEL_WORDS)


def _pay(title: str, figures: list[float]) -> PayRange:
    low, _, high = (quantiles(figures, n=4, method="inclusive") if len(figures) > 1
                    else (figures[0],) * 3)
    return PayRange(title=title, postings=len(figures), median=round(median(figures)),
                    low=round(low), high=round(high))


async def salaries(session: AsyncSession, q: str | None = None, location: str | None = None,
                   currency: str = "USD", now: datetime | None = None) -> SalariesOut:
    """Yearly base pay in full-time postings from the last 90 days, by job title. Titles that
    differ only in level ("Senior", "II") count together; duplicates count once."""
    now = now or datetime.now(UTC)
    query = select(JobPosting.title, JobPosting.salary_min, JobPosting.salary_max).where(
        JobPosting.duplicate_of_id.is_(None), JobPosting.salary_currency == currency,
        func.coalesce(JobPosting.posted_at, JobPosting.discovered_at) >= now - PAY_WINDOW,
        func.coalesce(JobPosting.salary_min, JobPosting.salary_max) >= MIN_YEARLY,
        or_(JobPosting.employment_type.is_(None),
            JobPosting.employment_type == EmploymentType.FULL_TIME))
    if q:
        query = query.where(JobPosting.title.icontains(q, autoescape=True))
    if location:
        query = query.where(JobPosting.location.icontains(location, autoescape=True))
    groups: dict[str, list[float]] = defaultdict(list)
    names: dict[str, Counter[str]] = defaultdict(Counter)
    for title, low, high in await session.execute(query):
        stated = [float(v) for v in (low, high) if v is not None]
        core = _core(title) or normalize_title(title)
        groups[core].append(sum(stated) / len(stated))
        names[core][title] += 1
    everything = [f for figures in groups.values() for f in figures]
    shown = [_pay(min(names[c], key=lambda t: (-names[c][t], len(t), t)), figures)
             for c, figures in groups.items() if len(figures) >= MIN_POSTINGS]
    return SalariesOut(
        currency=currency, days=PAY_WINDOW.days, postings=len(everything),
        overall=_pay(q or "All titles", everything) if len(everything) >= MIN_POSTINGS else None,
        titles=sorted(shown, key=lambda p: (-p.postings, p.title))[:100])


async def companies(session: AsyncSession, user_id: uuid.UUID,
                    q: str | None = None) -> list[CompanyOut]:
    """Companies with open jobs in the user's list, or that they follow."""
    best = (select(JobMatch.job_posting_id, func.max(JobMatch.score).label("score"))
            .where(JobMatch.user_id == user_id, JobMatch.hard_filter_passed.is_(True))
            .group_by(JobMatch.job_posting_id).subquery())
    rows = await session.execute(
        select(JobPosting.company_id, best.c.score, JobPosting.salary_min,
               JobPosting.salary_max, JobPosting.salary_currency)
        .join(UserJobState, UserJobState.job_posting_id == JobPosting.id)
        .outerjoin(best, best.c.job_posting_id == JobPosting.id)
        .where(UserJobState.user_id == user_id, JobPosting.company_id.is_not(None),
               JobPosting.status == JobStatus.ACTIVE, JobPosting.duplicate_of_id.is_(None),
               UserJobState.state.notin_([UserJobStateValue.DISMISSED,
                                          UserJobStateValue.EXCLUDED])))
    jobs: dict[uuid.UUID, list[tuple[int | None, float | None]]] = defaultdict(list)
    for company_id, score, low, high, currency in rows:
        stated = [float(v) for v in (low, high) if v is not None]
        pay = sum(stated) / len(stated) if stated and currency == "USD" else None
        jobs[company_id].append((score, pay if pay and pay >= MIN_YEARLY else None))
    followed = set(await session.scalars(select(UserWatchlist.company_id).where(
        UserWatchlist.user_id == user_id)))
    query = select(Company).where(Company.id.in_(set(jobs) | followed))
    if q:
        query = query.where(Company.name.icontains(q, autoescape=True))
    out = []
    for company in await session.scalars(query):
        found = jobs.get(company.id, [])
        scores = [s for s, _ in found if s is not None]
        pays = [p for _, p in found if p is not None]
        out.append(CompanyOut(
            id=company.id, name=company.name, open_jobs=len(found),
            best_score=max(scores, default=None),
            median_pay=round(median(pays)) if pays else None,
            followed=company.id in followed,
            can_follow=bool(company.ats_board_token) and company.board_status != "invalid"))
    return sorted(out, key=lambda c: (-(c.best_score or 0), -c.open_jobs, c.name.lower()))
