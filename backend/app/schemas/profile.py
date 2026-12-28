import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from app.db.enums import AutomationMode, EmploymentType, FactKind, FactStatus, WorkMode


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    first_name: str | None
    last_name: str | None
    headline: str | None
    contact_email: str | None
    phone: str | None
    location: str | None
    linkedin_url: str | None
    portfolio_url: str | None
    summary: str | None
    updated_at: datetime


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    headline: str | None = Field(default=None, max_length=300)
    contact_email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=40)
    location: str | None = Field(default=None, max_length=200)
    linkedin_url: HttpUrl | None = None
    portfolio_url: HttpUrl | None = None
    summary: str | None = Field(default=None, max_length=5000)


class FactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: FactKind
    status: FactStatus
    payload: dict[str, Any]
    parent_id: uuid.UUID | None
    source_resume_id: uuid.UUID | None
    source_span: str | None
    position: int
    verified_at: datetime | None


class FactUpdate(BaseModel):
    """Verify, reject or correct a fact. A correction is recorded as user-verified."""

    model_config = ConfigDict(extra="forbid")

    status: FactStatus | None = None
    payload: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _something(self) -> "FactUpdate":
        if self.status is None and self.payload is None:
            raise ValueError("Provide status or payload")
        if self.status == FactStatus.EXTRACTED:
            raise ValueError("A fact cannot be set back to extracted")
        return self


class FactCreate(BaseModel):
    """A fact the user adds by hand (e.g. a skill missing from the resume)."""

    model_config = ConfigDict(extra="forbid")

    kind: FactKind
    payload: dict[str, Any]
    parent_id: uuid.UUID | None = None


Month = Annotated[str, Field(pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$")]
Line = Annotated[str, Field(min_length=1, max_length=600)]


class JobEntryIn(BaseModel):
    """One job the user types in: the job and its lines are saved together."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    company: str = Field(min_length=1, max_length=200)
    start: Month
    end: Month | None = None  # None: this is the current job
    bullets: list[Line] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _order(self) -> "JobEntryIn":
        if self.end and self.end < self.start:
            raise ValueError("The end month is before the start month")
        return self


class VerifiedAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_key: str = Field(pattern=r"^[a-z0-9_]{2,100}$")
    question_text: str = Field(min_length=3, max_length=1000)
    answer: str = Field(min_length=1, max_length=4000)
    sensitive: bool = False
    reuse_allowed: bool = False


class VerifiedAnswerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    question_key: str
    question_text: str
    answer: str
    sensitive: bool
    reuse_allowed: bool
    confirmed_at: datetime


WEIGHT_KEYS = {"skills", "experience", "responsibilities", "education", "location", "industry"}


Tone = Literal["informal", "neutral", "formal"]


class PreferencesOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    target_titles: list[str]
    related_titles: list[str]
    preferred_industries: list[str]
    locations: list[str]
    work_modes: list[str]
    employment_types: list[str]
    seniority: str | None
    min_salary: Decimal | None
    salary_currency: str
    excluded_companies: list[str]
    excluded_industries: list[str]
    min_match_score: int
    freshness_days: int
    us_jobs_only: bool
    require_posting_date: bool
    excluded_title_words: list[str]
    automation_mode: AutomationMode
    daily_application_limit: int
    total_application_limit: int | None
    automation_paused: bool
    score_weights: dict[str, float]
    notification_settings: dict[str, Any]
    cover_letter_tone: str


DEFAULT_EMAIL_TYPES = ["approval_needed", "applied", "submission_uncertain", "digest"]
# Phone alerts: every submission, everything that needs the user, and the daily summary.
DEFAULT_PUSH_TYPES = ["applied", "application_failed", "approval_needed",
                      "manual_action_needed", "questions_needed", "submission_uncertain",
                      "digest"]


class NotificationSettings(BaseModel):
    """Stored in user_preferences.notification_settings."""

    model_config = ConfigDict(extra="forbid")

    email_enabled: bool = False
    email_types: list[str] = Field(default_factory=lambda: list(DEFAULT_EMAIL_TYPES),
                                   max_length=30)
    digest: Literal["off", "daily", "weekly"] = "daily"
    # The day before each booked interview; sent by every channel that is switched on.
    interview_reminders: bool = True
    # Push goes out only while a topic URL is saved (PUT /notifications/push).
    push_types: list[str] = Field(default_factory=lambda: list(DEFAULT_PUSH_TYPES),
                                  max_length=30)


class PreferencesUpdate(BaseModel):
    """Search preferences. Automation mode and limits change only through /automation."""

    model_config = ConfigDict(extra="forbid")

    target_titles: list[str] | None = Field(default=None, max_length=30)
    related_titles: list[str] | None = Field(default=None, max_length=50)
    preferred_industries: list[str] | None = Field(default=None, max_length=30)
    locations: list[str] | None = Field(default=None, max_length=30)
    work_modes: list[WorkMode] | None = None
    employment_types: list[EmploymentType] | None = None
    seniority: str | None = Field(default=None, max_length=50)
    min_salary: Decimal | None = Field(default=None, ge=0)
    salary_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    excluded_companies: list[str] | None = Field(default=None, max_length=200)
    excluded_industries: list[str] | None = Field(default=None, max_length=50)
    min_match_score: int | None = Field(default=None, ge=0, le=100)
    freshness_days: int | None = Field(default=None, ge=1, le=60)
    us_jobs_only: bool | None = None
    require_posting_date: bool | None = None
    excluded_title_words: list[str] | None = Field(default=None, max_length=50)
    score_weights: dict[str, float] | None = None
    notification_settings: NotificationSettings | None = None
    cover_letter_tone: Tone | None = None

    @field_validator("score_weights")
    @classmethod
    def _weights(cls, v: dict[str, float] | None) -> dict[str, float] | None:
        if v is None:
            return v
        if set(v) != WEIGHT_KEYS:
            raise ValueError(f"score_weights must have exactly these keys: {sorted(WEIGHT_KEYS)}")
        if any(w < 0 for w in v.values()) or abs(sum(v.values()) - 1.0) > 1e-6:
            raise ValueError("score_weights must be non-negative and sum to 1.0")
        return v


class AutomationUpdate(BaseModel):
    """Changing the automation mode is audited; autonomous mode needs the password again."""

    model_config = ConfigDict(extra="forbid")

    automation_mode: AutomationMode | None = None
    daily_application_limit: int | None = Field(default=None, ge=0, le=100)
    total_application_limit: int | None = Field(default=None, ge=0, le=10000)
    auto_prepare_applications: bool | None = None
    auto_approve_documents: bool | None = None
    max_auto_prepare_per_run: int | None = Field(default=None, ge=0, le=20)
    current_password: str | None = Field(default=None, max_length=128)


class AutomationState(BaseModel):
    automation_mode: AutomationMode
    automation_paused: bool
    daily_application_limit: int
    total_application_limit: int | None
    auto_prepare_applications: bool = False
    auto_approve_documents: bool = False
    max_auto_prepare_per_run: int = 3
    # Read-only facts from the server, not settings.
    live_submission_enabled: bool = False
    used_today: int = 0  # applications counted against today's limit (UTC day)
