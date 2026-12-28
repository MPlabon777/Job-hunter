import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.db.enums import ApplicationStatus

Kind = Literal["phone", "video", "onsite", "test", "other"]
Minutes = Annotated[int, Field(ge=5, le=600)]


class InterviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: uuid.UUID
    starts_at: AwareDatetime
    duration_minutes: Minutes = 45
    kind: Kind = "video"
    place: str | None = Field(default=None, max_length=1000)  # meeting link, address or number
    notes: str | None = Field(default=None, max_length=5000)


class InterviewUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    starts_at: AwareDatetime | None = None
    duration_minutes: Minutes | None = None
    kind: Kind | None = None
    place: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=5000)


class InterviewOut(BaseModel):
    id: uuid.UUID
    application_id: uuid.UUID
    job_id: uuid.UUID
    job_title: str
    company: str | None
    status: ApplicationStatus
    starts_at: datetime
    duration_minutes: int
    kind: str
    place: str | None
    notes: str | None


class Evidence(BaseModel):
    fact_id: uuid.UUID
    text: str


class PrepQuestion(BaseModel):
    question: str
    why: str
    group: Literal["skills", "gaps", "about you", "this job"]
    evidence: list[Evidence] = Field(default_factory=list)
    talking_point: str | None = None  # written by the AI, checked against the evidence
    tip: str | None = None


class PrepContent(BaseModel):
    questions: list[PrepQuestion]
    ask_them: list[str]


class PrepOut(PrepContent):
    job_id: uuid.UUID
    model: str | None
    created_at: datetime


class PracticeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=5, max_length=500)
    answer: str = Field(min_length=1, max_length=6000)


class PracticeOut(BaseModel):
    good: list[str]
    improve: list[str]
    used_llm: bool = False
