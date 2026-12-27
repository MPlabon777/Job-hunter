"""Interviews the user has booked, and the preparation notes for a job."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedString
from app.db.base import Base, IdMixin, TimestampMixin


class Interview(IdMixin, TimestampMixin, Base):
    __tablename__ = "interviews"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True, nullable=False
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, default=45, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="video", nullable=False)
    # Meeting links, addresses and interviewer names are personal: stored encrypted.
    place: Mapped[str | None] = mapped_column(EncryptedString(4096))
    notes: Mapped[str | None] = mapped_column(EncryptedString(16384))
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InterviewPrep(IdMixin, TimestampMixin, Base):
    __tablename__ = "interview_preps"
    __table_args__ = (UniqueConstraint("user_id", "job_posting_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    job_posting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_postings.id", ondelete="CASCADE"), nullable=False
    )
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    model: Mapped[str | None] = mapped_column(String(100))
