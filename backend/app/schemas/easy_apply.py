import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.db.enums import AutomationMode

# working   agents are on it                     review       read it and press Send
# documents documents wait for approval alone    question     a form question needs an answer
# by_hand   the user must finish it              unconfirmed  sent, but no confirmation seen
# sent      confirmed by the employer's site     stopped      nothing was sent; see detail
Stage = Literal["working", "review", "documents", "question", "by_hand", "unconfirmed", "sent",
                "stopped"]


class EasyMatch(BaseModel):
    job_id: uuid.UUID
    title: str
    company: str | None
    location: str | None
    remote_type: str | None
    salary_min: Decimal | None
    salary_max: Decimal | None
    salary_currency: str | None
    freshness: str
    score: int | None
    matched: list[str]
    not_shown: list[str]  # asked for, not evidenced in the verified profile
    one_tap: bool  # False: the agents cannot fill this form, the user applies there
    by_hand_reason: str | None
    apply_url: str
    liked: bool = False
    like_reasons: list[str] = []  # traits shared with jobs the user liked, when it moved up


class EasyItem(BaseModel):
    application_id: uuid.UUID
    job_id: uuid.UUID
    title: str
    company: str | None
    stage: Stage
    detail: str | None
    url: str | None = None  # where to finish it, for by_hand
    can_retry: bool = False
    updated_at: datetime


class EasyApplyOut(BaseModel):
    mode: AutomationMode
    paused: bool
    sends_unseen: bool  # autonomous with automatic document approval: Apply also submits
    has_verified_facts: bool
    live_submission_enabled: bool
    used_today: int
    daily_limit: int
    matches: list[EasyMatch]
    more_matches: int
    cover_letter_tone: str
    items: list[EasyItem]


class EasyApplyIn(BaseModel):
    job_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)


class Skipped(BaseModel):
    job_id: uuid.UUID
    reason: str


class EasyApplyStarted(BaseModel):
    started: list[uuid.UUID]  # job ids
    skipped: list[Skipped]


class SendIn(BaseModel):
    preview_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
