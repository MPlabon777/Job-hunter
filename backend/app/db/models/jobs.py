"""Shared job catalog (companies, sources, postings) and per-user job views and scores."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin
from app.db.enums import JobStatus, MatchCategory, UserJobStateValue
from app.db.types import str_enum


class Company(IdMixin, TimestampMixin, Base):
    __tablename__ = "companies"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    domain: Mapped[str | None] = mapped_column(String(255))
    ats_type: Mapped[str | None] = mapped_column(String(50))
    ats_board_token: Mapped[str | None] = mapped_column(String(255))
    # unchecked | ok | invalid (a 404 from the board API)
    board_status: Mapped[str] = mapped_column(String(20), default="unchecked", nullable=False)
    board_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserWatchlist(TimestampMixin, Base):
    """Companies whose public job boards a user wants searched."""

    __tablename__ = "user_watchlist"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True
    )


class JobSource(IdMixin, TimestampMixin, Base):
    __tablename__ = "job_sources"

    kind: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    rate_limit_per_min: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    terms_note: Mapped[str | None] = mapped_column(Text)
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JobPosting(IdMixin, TimestampMixin, Base):
    __tablename__ = "job_postings"
    __table_args__ = (UniqueConstraint("source_id", "source_job_id"),)

    company_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"), index=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_sources.id", ondelete="RESTRICT"), nullable=False
    )
    source_job_id: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    apply_url: Mapped[str | None] = mapped_column(String(1000))
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    location: Mapped[str | None] = mapped_column(String(300))
    remote_type: Mapped[str | None] = mapped_column(String(20))
    employment_type: Mapped[str | None] = mapped_column(String(30))
    salary_min: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    salary_max: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    salary_currency: Mapped[str | None] = mapped_column(String(3))
    description_html: Mapped[str | None] = mapped_column(Text)
    description_text: Mapped[str | None] = mapped_column(Text)
    required_skills: Mapped[list[str]] = mapped_column(ARRAY(String), default=list, nullable=False)
    experience_requirements: Mapped[str | None] = mapped_column(Text)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[JobStatus] = mapped_column(
        str_enum(JobStatus, "job_status"), default=JobStatus.ACTIVE, nullable=False
    )
    dedup_key: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_postings.id", ondelete="SET NULL")
    )


class UserJobState(TimestampMixin, Base):
    __tablename__ = "user_job_states"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    job_posting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_postings.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[UserJobStateValue] = mapped_column(
        str_enum(UserJobStateValue, "user_job_state"),
        default=UserJobStateValue.NEW,
        nullable=False,
    )


class JobMatch(IdMixin, TimestampMixin, Base):
    __tablename__ = "job_matches"
    __table_args__ = (UniqueConstraint("user_id", "job_posting_id", "weights_version"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    job_posting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_postings.id", ondelete="CASCADE"), nullable=False
    )
    hard_filter_passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rejection_reasons: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list, nullable=False
    )
    score: Mapped[int | None] = mapped_column(Integer)
    criteria: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    category: Mapped[MatchCategory] = mapped_column(
        str_enum(MatchCategory, "match_category"), nullable=False
    )
    explanation: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    weights_version: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str | None] = mapped_column(String(100))


class JobAnalysis(IdMixin, TimestampMixin, Base):
    __tablename__ = "job_analyses"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    job_posting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_postings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    summary: Mapped[str | None] = mapped_column(Text)
    requirements: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    responsibilities: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    matched: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    missing: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    company_research: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    legitimacy_flags: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list, nullable=False
    )
    screening_questions: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    evidence_urls: Mapped[list[str]] = mapped_column(ARRAY(String), default=list, nullable=False)
    model: Mapped[str | None] = mapped_column(String(100))
