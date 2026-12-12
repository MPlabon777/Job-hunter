import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ResumeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    is_original: bool
    parsed_at: datetime | None
    parse_error: str | None
    created_at: datetime


class ParseSummary(BaseModel):
    resume_id: uuid.UUID
    facts_created: int
    facts_by_kind: dict[str, int]
    contact_fields_found: list[str]
    profile_fields_filled: list[str]
    unparsed_lines: int
