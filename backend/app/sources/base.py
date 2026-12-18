"""The job-source adapter contract.

Every source (official API, licensed feed, mock) returns the same `NormalizedJob` model, so
discovery, deduplication and filtering never depend on where a job came from. Adding a new
source means writing one adapter class and registering it; nothing else changes.
"""

from datetime import datetime
from decimal import Decimal
from typing import ClassVar, Protocol

from pydantic import BaseModel, Field, HttpUrl, field_validator


class CompanyRef(BaseModel):
    """A company whose public job board an adapter can read (Greenhouse token, Lever site)."""

    name: str
    board_token: str


class SearchQuery(BaseModel):
    titles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    remote_ok: bool = True
    freshness_days: int = 7
    companies: list[CompanyRef] = Field(default_factory=list)
    max_results: int = 200


class NormalizedJob(BaseModel):
    source: str
    source_job_id: str
    company_name: str
    company_board_token: str | None = None
    title: str
    location: str | None = None
    remote_type: str | None = None  # remote | hybrid | onsite
    employment_type: str | None = None
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_currency: str | None = None
    description_html: str | None = None
    description_text: str | None = None
    canonical_url: HttpUrl
    apply_url: HttpUrl | None = None
    posted_at: datetime | None = None
    ats_type: str | None = None  # the employer ATS behind apply_url, when known
    complete_feed: bool = False  # True when the source lists every open job of the company

    @field_validator("title", "location")
    @classmethod
    def _fit_column(cls, v: str | None) -> str | None:
        # Both columns hold 300 characters; one posting listing 30 offices in its location
        # must not fail the whole search.
        if v is not None and len(v) > 300:
            return v[:297].rstrip() + "..."
        return v


class SourceResult(BaseModel):
    jobs: list[NormalizedJob] = Field(default_factory=list)
    # Boards that were read completely: jobs missing from them are closed.
    complete_boards: list[str] = Field(default_factory=list)
    invalid_boards: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class SourceError(Exception):
    pass


class JobSourceAdapter(Protocol):
    kind: ClassVar[str]
    display_name: ClassVar[str]
    terms_note: ClassVar[str]

    async def search(self, query: SearchQuery) -> SourceResult: ...
