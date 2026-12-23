"""Request and response models for the browser extension API (/api/v1/extension)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, HttpUrl

from app.automation.fields import FieldKind
from app.db.enums import ApplicationStatus, DocumentStatus, MatchCategory

# "auto" means the extension acted on its own when a page loaded; "manual" means the user
# clicked a button. Auto actions stop while the user's automation is paused.
Trigger = Literal["auto", "manual"]


class ExtensionLogin(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ExtensionRefresh(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class ExtensionTokens(BaseModel):
    """The extension has no cookie jar it can rely on across sites, so the refresh token is
    returned in the body. It rotates on every use, exactly like the dashboard's cookie."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105 (OAuth token type, not a secret)
    expires_in: int


class PageJob(BaseModel):
    """What the extension read from the page the user is on."""

    page_url: HttpUrl
    title: str | None = Field(default=None, max_length=300)
    company: str | None = Field(default=None, max_length=255)
    location: str | None = Field(default=None, max_length=300)
    description_text: str | None = Field(default=None, max_length=60_000)


class ResolvedJob(BaseModel):
    job_id: uuid.UUID
    title: str
    company: str | None
    created: bool  # True when this page was not in the catalog and was added from the page
    application_id: uuid.UUID | None
    application_status: ApplicationStatus | None
    submitted_at: datetime | None


class MaterialsIn(BaseModel):
    use_llm: bool = True
    regenerate: bool = False
    trigger: Trigger = "manual"


class DocumentRef(BaseModel):
    kind: Literal["resume", "cover_letter"]
    id: uuid.UUID
    status: DocumentStatus
    created_at: datetime
    reused: bool  # an existing version for this job was reused instead of generating again
    filename: str
    download_path: str
    text_preview: str | None = None


class MaterialsOut(BaseModel):
    job_id: uuid.UUID
    resume: DocumentRef | None
    cover_letter: DocumentRef | None
    problems: list[str] = Field(default_factory=list)


class PageField(BaseModel):
    """A form control as the extension sees it. `name` is the extension's own key for the
    control (its name, id, or a generated key); values come back keyed the same way."""

    name: str = Field(min_length=1, max_length=300)
    label: str = Field(max_length=2000)
    kind: FieldKind
    required: bool = False
    options: list[str] = Field(default_factory=list, max_length=500)
    accept: str | None = Field(default=None, max_length=300)
    max_length: int | None = Field(default=None, ge=1)  # the control's maxlength, if any


class FillPlanIn(BaseModel):
    job_id: uuid.UUID | None = None
    page_url: HttpUrl
    fields: list[PageField] = Field(max_length=400)
    resume_version_id: uuid.UUID | None = None
    cover_letter_id: uuid.UUID | None = None
    # When False, only documents the user already approved are attached.
    allow_drafts: bool = True
    # Answer common questions with no saved answer ("why us", salary, start date, voluntary
    # demographics) with general answers built from verified facts. See general_answers.py.
    general_answers: bool = True
    # The tailored documents are still being made: leave the fields that need them out of the
    # plan and name them in `waiting`, so the rest of the form can be filled meanwhile.
    documents_pending: bool = False
    trigger: Trigger = "manual"


class FillValue(BaseModel):
    name: str
    label: str
    kind: str
    value: str
    source: str
    source_ref: str | None = None
    sensitive: bool = False


class FillFile(BaseModel):
    name: str
    label: str
    document: DocumentRef


class FillEscalation(BaseModel):
    name: str
    label: str
    reason: str
    required: bool
    sensitive: bool = False
    # Job-Hunter never answers this one, even from a saved answer.
    always_ask: bool = False


class FillPlanOut(BaseModel):
    values: list[FillValue]
    files: list[FillFile]
    escalations: list[FillEscalation]
    skipped_optional: list[str]
    waiting: list[str] = Field(default_factory=list)  # field names that need the documents
    complete: bool  # every required field has a value or a file
    already_applied: bool
    submitted_at: datetime | None = None
    notes: list[str] = Field(default_factory=list)


class MarkAppliedIn(BaseModel):
    page_url: HttpUrl | None = None
    resume_version_id: uuid.UUID | None = None
    cover_letter_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=1000)


class MarkAppliedOut(BaseModel):
    application_id: uuid.UUID
    status: ApplicationStatus
    submitted_at: datetime | None


class MatchIn(BaseModel):
    refresh: bool = False  # score again, e.g. after the profile changed
    trigger: Trigger = "manual"


class MatchOut(BaseModel):
    job_id: uuid.UUID
    score: int | None
    category: MatchCategory
    matched: list[str]  # skills the posting asks for that the profile shows
    missing: list[str]  # skills it asks for that the profile does not show
    disqualifiers: list[str]  # the user's own hard rules this job breaks
    warnings: list[str]  # signs of a stale or suspicious posting
    saved: bool


class AddSkillIn(BaseModel):
    skill: str = Field(min_length=1, max_length=100)


class PanelAnswer(BaseModel):
    """An answer the user gave in the panel to a question on the page."""

    question: str = Field(min_length=3, max_length=1000)
    kind: FieldKind
    options: list[str] = Field(default_factory=list, max_length=500)
    answer: str = Field(min_length=1, max_length=4000)


class PanelAnswersIn(BaseModel):
    job_id: uuid.UUID | None = None
    answers: list[PanelAnswer] = Field(min_length=1, max_length=50)


class SavedPanelAnswer(BaseModel):
    question: str
    key: str
    # The general question this now answers on every form, or None when it was saved for this
    # exact question only.
    covers: str | None


class DraftIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    max_length: int | None = Field(default=None, ge=1)


class DraftOut(BaseModel):
    text: str | None
    reason: str | None = None
