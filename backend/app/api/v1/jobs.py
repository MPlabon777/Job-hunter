import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, status
from sqlalchemy import Select, delete, func, or_, select

from app.api.deps import CurrentUser, LLMDep, SessionDep
from app.core.config import get_settings
from app.core.errors import NotFoundError
from app.db.enums import EmploymentType, UserJobStateValue
from app.db.models import (
    AgentRun,
    Company,
    JobMatch,
    JobPosting,
    JobSource,
    UserJobState,
    UserPreferences,
    UserWatchlist,
)
from app.schemas.jobs import (
    JobDetail,
    JobOut,
    JobStateUpdate,
    SearchRunOut,
    WatchlistCompanyIn,
    WatchlistCompanyOut,
)
from app.services import audit
from app.services import jobs as job_store
from app.services.easy_apply import freshness_band
from app.sources.normalize import normalize_company
from app.sources.seed_companies import SEED_COMPANIES

router = APIRouter(tags=["jobs"])
# Seniority as job titles state it (whole words, PostgreSQL syntax).
LEVEL_TITLES = {
    "entry": r"\m(entry|junior|jr|intern|internship|graduate|trainee|apprentice)\M",
    "senior": r"\m(senior|sr)\M",
    "lead": r"\m(lead|staff|principal|manager|director|head|vp)\M",
}


def _base_query(user_id: uuid.UUID) -> Select:  # type: ignore[type-arg]
    latest_match = (
        select(JobMatch.job_posting_id, JobMatch.score, JobMatch.category)
        .where(JobMatch.user_id == user_id)
        .distinct(JobMatch.job_posting_id)
        .order_by(JobMatch.job_posting_id, JobMatch.created_at.desc())
        .subquery()
    )
    return (
        select(JobPosting, Company.name, JobSource.kind, UserJobState.state,
               latest_match.c.score, latest_match.c.category)
        .join(UserJobState, UserJobState.job_posting_id == JobPosting.id)
        .join(JobSource, JobSource.id == JobPosting.source_id)
        .outerjoin(Company, Company.id == JobPosting.company_id)
        .outerjoin(latest_match, latest_match.c.job_posting_id == JobPosting.id)
        .where(UserJobState.user_id == user_id, JobPosting.duplicate_of_id.is_(None))
    )


def _out(row: tuple, now: datetime, detail: bool = False) -> JobOut:  # type: ignore[type-arg]
    posting, company, source, state, score, category = row
    data = dict(
        id=posting.id, title=posting.title, company=company, location=posting.location,
        remote_type=posting.remote_type, employment_type=posting.employment_type,
        salary_min=posting.salary_min, salary_max=posting.salary_max,
        salary_currency=posting.salary_currency, posted_at=posting.posted_at,
        discovered_at=posting.discovered_at, status=posting.status, source=source,
        canonical_url=posting.canonical_url, apply_url=posting.apply_url,
        required_skills=posting.required_skills, state=state,
        freshness=freshness_band(posting.posted_at, now),
        attribution="Jobs by Adzuna" if source == "adzuna" else None,
        match_score=score, match_category=category,
    )
    if detail:
        return JobDetail(**data, description_text=posting.description_text,
                         description_html=posting.description_html,
                         experience_requirements=posting.experience_requirements)
    return JobOut(**data)


@router.get("/jobs", response_model=list[JobOut])
async def list_jobs(
    user: CurrentUser,
    session: SessionDep,
    state: Annotated[UserJobStateValue | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    remote_type: Annotated[str | None, Query()] = None,
    source: Annotated[str | None, Query()] = None,
    posted_within_days: Annotated[int | None, Query(ge=1, le=90)] = None,
    employment_type: Annotated[EmploymentType | None, Query()] = None,
    level: Annotated[Literal["entry", "mid", "senior", "lead"] | None, Query()] = None,
    min_salary: Annotated[int | None, Query(ge=0, le=10_000_000)] = None,
    location: Annotated[str | None, Query(max_length=100)] = None,
    company_id: Annotated[uuid.UUID | None, Query()] = None,
    include_closed: bool = False,
    sort: Literal["posted", "discovered", "score"] = "posted",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[JobOut]:
    now = datetime.now(UTC)
    query = _base_query(user.id)
    if state:
        query = query.where(UserJobState.state == state)
    else:
        query = query.where(UserJobState.state.notin_([UserJobStateValue.DISMISSED,
                                                        UserJobStateValue.EXCLUDED]))
    if not include_closed:
        query = query.where(JobPosting.status != "closed")
    if q:
        like = f"%{q}%"
        query = query.where(or_(JobPosting.title.ilike(like), Company.name.ilike(like)))
    if remote_type:
        query = query.where(JobPosting.remote_type == remote_type)
    if source:
        query = query.where(JobSource.kind == source)
    if posted_within_days:
        query = query.where(JobPosting.posted_at >= now - timedelta(days=posted_within_days))
    if employment_type:
        query = query.where(JobPosting.employment_type == employment_type)
    if level == "mid":  # a title that names no other level
        for pattern in LEVEL_TITLES.values():
            query = query.where(~JobPosting.title.regexp_match(pattern, flags="i"))
    elif level:
        query = query.where(JobPosting.title.regexp_match(LEVEL_TITLES[level], flags="i"))
    if min_salary:  # jobs that can pay this much; ones that state no pay are left out
        query = query.where(func.coalesce(JobPosting.salary_max, JobPosting.salary_min)
                            >= min_salary)
    if location:
        query = query.where(JobPosting.location.icontains(location, autoescape=True))
    if company_id:
        query = query.where(JobPosting.company_id == company_id)
    order: Any = {
        "posted": JobPosting.posted_at.desc().nulls_last(),
        "discovered": JobPosting.discovered_at.desc(),
        "score": func.coalesce(list(query.selected_columns)[-2], -1).desc(),
    }[sort]
    rows = await session.execute(query.order_by(order, JobPosting.id).limit(limit).offset(offset))
    return [_out(tuple(r), now) for r in rows]


@router.get("/jobs/{job_id}", response_model=JobDetail)
async def get_job(job_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> JobOut:
    row = (await session.execute(_base_query(user.id).where(JobPosting.id == job_id))).first()
    if row is None:
        raise NotFoundError("Job not found")
    detail = _out(tuple(row), datetime.now(UTC), detail=True)
    dups = await session.execute(
        select(JobPosting.canonical_url, JobSource.kind)
        .join(JobSource, JobSource.id == JobPosting.source_id)
        .where(JobPosting.duplicate_of_id == job_id)
    )
    assert isinstance(detail, JobDetail)
    detail.duplicates = [{"source": kind, "url": url} for url, kind in dups]
    return detail


@router.patch("/jobs/{job_id}/state", response_model=dict[str, str])
async def update_job_state(
    job_id: uuid.UUID, body: JobStateUpdate, user: CurrentUser, session: SessionDep
) -> dict[str, str]:
    state = await session.get(UserJobState, (user.id, job_id))
    if state is None:
        raise NotFoundError("Job not found")
    state.state = body.state
    await session.commit()
    return {"state": state.state.value}


@router.post("/companies/{company_id}/exclude", response_model=dict[str, int])
async def exclude_company(company_id: uuid.UUID, user: CurrentUser, session: SessionDep
                          ) -> dict[str, int]:
    company = await session.get(Company, company_id)
    prefs = await session.get(UserPreferences, user.id)
    if company is None or prefs is None:
        raise NotFoundError("Company not found")
    if normalize_company(company.name) not in {normalize_company(c)
                                               for c in prefs.excluded_companies}:
        prefs.excluded_companies = [*prefs.excluded_companies, company.name]
    states = await session.scalars(
        select(UserJobState).join(JobPosting, JobPosting.id == UserJobState.job_posting_id)
        .where(UserJobState.user_id == user.id, JobPosting.company_id == company_id)
    )
    count = 0
    for st in states:
        st.state = UserJobStateValue.EXCLUDED
        count += 1
    await audit.record(session, action="company.exclude", user_id=user.id,
                       target_type="company", target_id=company_id)
    await session.commit()
    return {"jobs_excluded": count}


# ---- searches ---------------------------------------------------------------------------

@router.post("/searches", response_model=SearchRunOut | dict[str, str],
             status_code=status.HTTP_202_ACCEPTED)
async def start_search(
    user: CurrentUser, session: SessionDep, llm: LLMDep
) -> SearchRunOut | dict[str, str]:
    """Queue a discovery run, or run it inline when Celery runs eagerly (development)."""
    settings = get_settings()
    if settings.celery_eager:
        from app.agents.orchestrator.discovery_flow import discover_and_score
        from app.sources.registry import build_adapters

        summary = await discover_and_score(session, user.id, build_adapters(), llm,
                                           trigger="manual")
        run = await session.get(AgentRun, summary.run_id)
        assert run is not None
        return SearchRunOut.model_validate(run, from_attributes=True)
    from app.workers.tasks import discover_for_user

    task = discover_for_user.delay(str(user.id), "manual")
    return {"status": "queued", "task_id": task.id}


@router.get("/searches", response_model=list[SearchRunOut])
async def list_searches(user: CurrentUser, session: SessionDep) -> list[SearchRunOut]:
    rows = await session.scalars(
        select(AgentRun).where(AgentRun.user_id == user.id, AgentRun.agent == "search")
        .order_by(AgentRun.started_at.desc()).limit(20)
    )
    return [SearchRunOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("/searches/{run_id}", response_model=SearchRunOut)
async def get_search(run_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> SearchRunOut:
    run = await session.scalar(select(AgentRun).where(AgentRun.id == run_id,
                                                      AgentRun.user_id == user.id))
    if run is None:
        raise NotFoundError("Search run not found")
    return SearchRunOut.model_validate(run, from_attributes=True)


# ---- watchlist --------------------------------------------------------------------------

@router.get("/watchlist", response_model=list[WatchlistCompanyOut])
async def list_watchlist(user: CurrentUser, session: SessionDep) -> list[WatchlistCompanyOut]:
    rows = await session.scalars(
        select(Company).join(UserWatchlist, UserWatchlist.company_id == Company.id)
        .where(UserWatchlist.user_id == user.id).order_by(Company.name)
    )
    return [WatchlistCompanyOut.model_validate(r) for r in rows]


@router.post("/watchlist", response_model=WatchlistCompanyOut,
             status_code=status.HTTP_201_CREATED)
async def add_watchlist(body: WatchlistCompanyIn, user: CurrentUser, session: SessionDep
                        ) -> WatchlistCompanyOut:
    company = await job_store.get_or_create_company(session, body.name, body.ats_type,
                                                    body.board_token)
    if company.ats_board_token != body.board_token:
        company.ats_type, company.ats_board_token = body.ats_type, body.board_token
        company.board_status = "unchecked"
    await session.flush()
    if await session.get(UserWatchlist, (user.id, company.id)) is None:
        session.add(UserWatchlist(user_id=user.id, company_id=company.id))
    await session.commit()
    return WatchlistCompanyOut.model_validate(company)


@router.post("/watchlist/seed", response_model=dict[str, int])
async def seed_watchlist(user: CurrentUser, session: SessionDep) -> dict[str, int]:
    """Add the starter list of companies with public Greenhouse or Lever boards."""
    added = 0
    for name, ats, token in SEED_COMPANIES:
        company = await job_store.get_or_create_company(session, name, ats, token)
        await session.flush()
        if await session.get(UserWatchlist, (user.id, company.id)) is None:
            session.add(UserWatchlist(user_id=user.id, company_id=company.id))
            added += 1
    await session.commit()
    return {"added": added}


@router.delete("/watchlist/{company_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_watchlist(company_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> None:
    await session.execute(delete(UserWatchlist).where(UserWatchlist.user_id == user.id,
                                                      UserWatchlist.company_id == company_id))
    await session.commit()
