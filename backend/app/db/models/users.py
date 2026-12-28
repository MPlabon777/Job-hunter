"""Accounts, profiles, preferences, verified facts and verified answers."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedString
from app.db.base import Base, IdMixin, TimestampMixin
from app.db.enums import AutomationMode, FactKind, FactStatus
from app.db.types import str_enum

DEFAULT_SCORE_WEIGHTS: dict[str, float] = {
    "skills": 0.30,
    "experience": 0.25,
    "responsibilities": 0.20,
    "education": 0.10,
    "location": 0.10,
    "industry": 0.05,
}


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(CITEXT, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RefreshToken(IdMixin, Base):
    """Opaque refresh tokens (hash only). A family shares one family_id across rotations."""

    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class UserProfile(TimestampMixin, Base):
    __tablename__ = "user_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    first_name: Mapped[str | None] = mapped_column(String(100))
    last_name: Mapped[str | None] = mapped_column(String(100))
    headline: Mapped[str | None] = mapped_column(String(300))
    contact_email: Mapped[str | None] = mapped_column(EncryptedString(512))
    phone: Mapped[str | None] = mapped_column(EncryptedString(512))
    location: Mapped[str | None] = mapped_column(String(200))
    linkedin_url: Mapped[str | None] = mapped_column(String(500))
    portfolio_url: Mapped[str | None] = mapped_column(String(500))
    summary: Mapped[str | None] = mapped_column(Text)


class ProfileFact(IdMixin, TimestampMixin, Base):
    """One atomic, attributable claim about the user. Generators may only use verified facts."""

    __tablename__ = "profile_facts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    kind: Mapped[FactKind] = mapped_column(str_enum(FactKind, "fact_kind"), nullable=False)
    status: Mapped[FactStatus] = mapped_column(
        str_enum(FactStatus, "fact_status"), default=FactStatus.EXTRACTED, nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profile_facts.id", ondelete="CASCADE"), index=True
    )
    source_resume_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("resumes.id", ondelete="SET NULL"), index=True
    )
    source_span: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536))


class UserPreferences(TimestampMixin, Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    target_titles: Mapped[list[str]] = mapped_column(ARRAY(String), default=list, nullable=False)
    related_titles: Mapped[list[str]] = mapped_column(ARRAY(String), default=list, nullable=False)
    preferred_industries: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list, nullable=False
    )
    locations: Mapped[list[str]] = mapped_column(ARRAY(String), default=list, nullable=False)
    work_modes: Mapped[list[str]] = mapped_column(ARRAY(String), default=list, nullable=False)
    employment_types: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list, nullable=False
    )
    seniority: Mapped[str | None] = mapped_column(String(50))
    min_salary: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    salary_currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    excluded_companies: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list, nullable=False
    )
    excluded_industries: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list, nullable=False
    )
    min_match_score: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    # Strict autopilot rules (app/agents/orchestrator/pick_rules.py). Off by default.
    us_jobs_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    require_posting_date: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    excluded_title_words: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list, nullable=False
    )
    freshness_days: Mapped[int] = mapped_column(Integer, default=7, nullable=False)
    automation_mode: Mapped[AutomationMode] = mapped_column(
        str_enum(AutomationMode, "automation_mode"),
        default=AutomationMode.RESEARCH_ONLY,
        server_default=AutomationMode.RESEARCH_ONLY.value,
        nullable=False,
    )
    daily_application_limit: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    total_application_limit: Mapped[int | None] = mapped_column(Integer)
    automation_paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Scheduled runs prepare applications for new top matches (assisted/autonomous only).
    auto_prepare_applications: Mapped[bool] = mapped_column(Boolean, default=False,
                                                            nullable=False)
    # Autonomous mode only: approve generated documents without asking. Off by default.
    auto_approve_documents: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Used for every generated letter unless another tone is asked for.
    cover_letter_tone: Mapped[str] = mapped_column(String(20), default="neutral",
                                                   server_default="neutral", nullable=False)
    max_auto_prepare_per_run: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    score_weights: Mapped[dict[str, float]] = mapped_column(
        JSONB, default=lambda: dict(DEFAULT_SCORE_WEIGHTS), nullable=False
    )
    notification_settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, nullable=False
    )
    # Phone push alerts (ntfy): topic URL and optional access token, stored encrypted.
    push_url: Mapped[str | None] = mapped_column(EncryptedString(2048))
    push_token: Mapped[str | None] = mapped_column(EncryptedString(1024))


class UserVerifiedAnswer(IdMixin, TimestampMixin, Base):
    """User-confirmed answers to recurring application questions (e.g. work authorization)."""

    __tablename__ = "user_verified_answers"
    __table_args__ = (UniqueConstraint("user_id", "question_key"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    question_key: Mapped[str] = mapped_column(String(100), nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(EncryptedString(4096), nullable=False)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reuse_allowed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
