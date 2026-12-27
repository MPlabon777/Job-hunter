import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.enums import ApplicationStatus, DocumentStatus


class Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class MatchOut(Orm):
    job_posting_id: uuid.UUID
    hard_filter_passed: bool
    rejection_reasons: list[str]
    score: int | None
    category: str
    criteria: dict[str, Any]
    explanation: dict[str, Any]
    weights_version: str
    model: str | None
    created_at: datetime


class AnalysisOut(Orm):
    id: uuid.UUID
    job_posting_id: uuid.UUID
    summary: str | None
    requirements: dict[str, Any]
    responsibilities: list[str]
    matched: list[Any]
    missing: list[Any]
    company_research: dict[str, Any]
    legitimacy_flags: list[str]
    evidence_urls: list[str]
    model: str | None
    created_at: datetime


class GenerateIn(BaseModel):
    use_llm: bool = True


class CoverLetterIn(GenerateIn):
    tone: str | None = Field(default=None, max_length=50,
                             description="The tone in your preferences when left out")
    max_words: int = Field(default=300, ge=120, le=600)


class CoverLetterEdit(BaseModel):
    content: str = Field(min_length=50, max_length=8000)


class ResumeVersionOut(Orm):
    id: uuid.UUID
    resume_id: uuid.UUID
    job_posting_id: uuid.UUID | None
    content: dict[str, Any]
    fact_ids: list[uuid.UUID]
    model: str | None
    prompt_version: str | None
    status: DocumentStatus
    decided_at: datetime | None
    created_at: datetime


class CoverLetterOut(Orm):
    id: uuid.UUID
    job_posting_id: uuid.UUID | None
    content: str
    fact_ids: list[uuid.UUID]
    tone: str | None
    model: str | None
    prompt_version: str | None
    status: DocumentStatus
    decided_at: datetime | None
    created_at: datetime


class DocumentDecision(BaseModel):
    approved: bool
    reason: str | None = Field(default=None, max_length=500)


class PrepareApplicationIn(BaseModel):
    use_llm: bool = True
    force: bool = Field(default=False, description="Prepare even if the job failed your rules "
                                                  "or minimum score")


class ApplicationEventOut(Orm):
    from_status: str | None
    to_status: str
    actor: str
    evidence: dict[str, Any]
    created_at: datetime


class ApprovalOut(Orm):
    id: uuid.UUID
    kind: str
    payload_snapshot: dict[str, Any]
    snapshot_hash: str
    status: str
    decided_at: datetime | None
    created_at: datetime


class ApplicationOut(Orm):
    id: uuid.UUID
    job_posting_id: uuid.UUID
    job_title: str | None = None
    company: str | None = None
    status: ApplicationStatus
    resume_version_id: uuid.UUID | None
    cover_letter_id: uuid.UUID | None
    ats_type: str | None
    submitted_at: datetime | None
    confirmation: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    needs_you: bool = False  # waiting on the user (approval, manual step, questions, confirm)


class ApplicationDetail(ApplicationOut):
    events: list[ApplicationEventOut] = Field(default_factory=list)
    approvals: list[ApprovalOut] = Field(default_factory=list)


class PipelineOut(BaseModel):
    application: ApplicationOut
    status: str
    halt_reason: str | None = None
    steps: list[str] = Field(default_factory=list)
    score: int | None = None


class StatusUpdate(BaseModel):
    status: ApplicationStatus
    note: str | None = Field(default=None, max_length=1000)


class AgentRunOut(Orm):
    id: uuid.UUID
    agent: str
    status: str
    thread_id: str | None
    started_at: datetime | None
    finished_at: datetime | None
    tokens_in: int
    tokens_out: int
    summary: dict[str, Any]
    error: str | None


class AgentLogOut(Orm):
    level: str
    message: str
    data: dict[str, Any]
    created_at: datetime


class AgentRunDetail(AgentRunOut):
    logs: list[AgentLogOut] = Field(default_factory=list)


class AnswerOut(Orm):
    id: uuid.UUID
    field_label: str
    field_type: str
    answer: str | None
    source: str
    source_ref: str | None
    sensitive: bool
