"""Store normalized jobs: upsert, cross-source deduplication and closure of stale postings."""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
from app.db.enums import JobStatus
from app.db.models import Company, JobPosting, JobSource
from app.sources.base import NormalizedJob
from app.sources.normalize import (
    content_hash,
    dedup_key,
    experience_requirement,
    extract_skills,
    normalize_company,
    required_text,
)

# Lower rank wins when two sources carry the same job: the employer's own feed is canonical.
# Pages added from the browser extension never outrank a real source.
SOURCE_RANK = {"greenhouse": 0, "lever": 0, "ashby": 0, "smartrecruiters": 0, "workable": 0,
               "mock": 0,
               "adzuna": 1, "theirstack": 1, "browser_extension": 2}
# Employer job boards a watchlist can follow.
BOARD_SOURCES = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable")
DUPLICATE_CONTAINMENT = 0.8


@dataclass
class UpsertOutcome:
    posting: JobPosting
    created: bool
    duplicate: bool


def _shingles(text: str | None, size: int = 3) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {" ".join(words[i : i + size]) for i in range(max(len(words) - size + 1, 0))}


def description_containment(a: str | None, b: str | None) -> float | None:
    """Share of the shorter description's 3-word shingles found in the longer one.

    Containment (not Jaccard) because aggregators show truncated snippets of the same text.
    Returns None when either side has too little text to compare.
    """
    sa, sb = _shingles(a), _shingles(b)
    if len(sa) < 5 or len(sb) < 5:
        return None
    return len(sa & sb) / min(len(sa), len(sb))


async def get_source(session: AsyncSession, kind: str) -> JobSource:
    source = await session.scalar(select(JobSource).where(JobSource.kind == kind))
    if source is None:
        raise LookupError(f"Job source '{kind}' is not registered")
    return source


async def get_or_create_company(
    session: AsyncSession, name: str, ats_type: str | None = None, token: str | None = None
) -> Company:
    normalized = normalize_company(name) or name.lower()
    company = await session.scalar(select(Company).where(Company.normalized_name == normalized))
    if company is None:
        company = Company(id=uuid7(), name=name, normalized_name=normalized)
        session.add(company)
    if ats_type and token and not company.ats_board_token and ats_type in BOARD_SOURCES:
        company.ats_type, company.ats_board_token = ats_type, token
    return company


async def upsert_job(
    session: AsyncSession, job: NormalizedJob, source: JobSource, now: datetime
) -> UpsertOutcome:
    company = await get_or_create_company(
        session, job.company_name, job.ats_type, job.company_board_token
    )
    await session.flush()
    digest = content_hash(job.title, job.location, job.description_text, str(job.apply_url))
    existing = await session.scalar(
        select(JobPosting).where(
            JobPosting.source_id == source.id, JobPosting.source_job_id == job.source_job_id
        )
    )
    if existing is not None:
        existing.last_seen_at = now
        existing.status = JobStatus.ACTIVE
        if existing.content_hash != digest:
            _apply(existing, job, digest)
        return UpsertOutcome(
            existing, created=False, duplicate=existing.duplicate_of_id is not None
        )

    posting = JobPosting(
        id=uuid7(),
        company_id=company.id,
        source_id=source.id,
        source_job_id=job.source_job_id,
        discovered_at=now,
        last_seen_at=now,
        status=JobStatus.ACTIVE,
        dedup_key=dedup_key(job.company_name, job.title, job.location),
    )
    _apply(posting, job, digest)
    session.add(posting)
    await session.flush()
    duplicate = await _link_duplicate(session, posting, source.kind)
    return UpsertOutcome(posting, created=True, duplicate=duplicate)


def _apply(posting: JobPosting, job: NormalizedJob, digest: str) -> None:
    posting.title = job.title
    posting.location = job.location
    posting.remote_type = job.remote_type
    posting.employment_type = job.employment_type
    posting.salary_min = job.salary_min
    posting.salary_max = job.salary_max
    posting.salary_currency = job.salary_currency
    posting.description_html = job.description_html
    posting.description_text = job.description_text
    posting.canonical_url = str(job.canonical_url)
    posting.apply_url = str(job.apply_url) if job.apply_url else None
    posting.posted_at = job.posted_at
    posting.required_skills = extract_skills(required_text(job.description_text))
    posting.experience_requirements = experience_requirement(job.description_text)
    posting.content_hash = digest


async def _link_duplicate(session: AsyncSession, posting: JobPosting, source_kind: str) -> bool:
    """Link the same opening seen on another source. The better-ranked source stays canonical."""
    candidates = await session.execute(
        select(JobPosting, JobSource.kind)
        .join(JobSource, JobSource.id == JobPosting.source_id)
        .where(
            JobPosting.dedup_key == posting.dedup_key,
            JobPosting.id != posting.id,
            JobPosting.duplicate_of_id.is_(None),
            JobPosting.status == JobStatus.ACTIVE,
        )
    )
    for other, other_kind in candidates:
        same_url = other.canonical_url == posting.canonical_url or (
            other.apply_url is not None and other.apply_url == posting.apply_url
        )
        containment = description_containment(other.description_text, posting.description_text)
        if other_kind == source_kind and not same_url:
            continue  # one source listing two openings with the same title is two jobs
        if not (same_url or containment is None or containment >= DUPLICATE_CONTAINMENT):
            continue
        if SOURCE_RANK.get(source_kind, 1) < SOURCE_RANK.get(other_kind, 1):
            other.duplicate_of_id = posting.id
            return False
        posting.duplicate_of_id = other.id
        return True
    return False


async def close_missing(
    session: AsyncSession, source: JobSource, company_ids: list[uuid.UUID], run_started: datetime
) -> int:
    """For boards read completely, any active job not seen in this run has been taken down."""
    if not company_ids:
        return 0
    result = await session.execute(
        update(JobPosting)
        .where(
            JobPosting.source_id == source.id,
            JobPosting.company_id.in_(company_ids),
            JobPosting.status == JobStatus.ACTIVE,
            JobPosting.last_seen_at < run_started,
        )
        .values(status=JobStatus.CLOSED, updated_at=datetime.now(UTC))
    )
    return result.rowcount or 0  # type: ignore[attr-defined]
