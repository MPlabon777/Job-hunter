import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.enums import JobStatus, UserJobStateValue


class JobOut(BaseModel):
    id: uuid.UUID
    title: str
    company: str | None
    location: str | None
    remote_type: str | None
    employment_type: str | None
    salary_min: Decimal | None
    salary_max: Decimal | None
    salary_currency: str | None
    posted_at: datetime | None
    discovered_at: datetime
    status: JobStatus
    source: str
    canonical_url: str
    apply_url: str | None
    required_skills: list[str]
    state: UserJobStateValue
    freshness: str
    attribution: str | None = None
    match_score: int | None = None
    match_category: str | None = None


class JobDetail(JobOut):
    description_text: str | None
    description_html: str | None
    experience_requirements: str | None
    duplicates: list[dict[str, str]] = Field(default_factory=list)


class JobStateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: UserJobStateValue


class SearchRunOut(BaseModel):
    id: uuid.UUID
    agent: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    summary: dict[str, Any]


class WatchlistCompanyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=255)
    ats_type: str = Field(pattern=r"^(greenhouse|lever|ashby|smartrecruiters|workable)$")
    # Ashby and Lever board names may contain dots (rivianvw.tech); a name of dots alone
    # would change the API path, so it is refused.
    board_token: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")

    @field_validator("board_token")
    @classmethod
    def _not_dots_only(cls, value: str) -> str:
        if not value.strip("."):
            raise ValueError("board name cannot be only dots")
        return value


class WatchlistCompanyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    ats_type: str | None
    ats_board_token: str | None
    board_status: str
    board_checked_at: datetime | None
