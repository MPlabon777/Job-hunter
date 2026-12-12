"""Closed value sets shared by models, schemas and services."""

from enum import StrEnum


class AutomationMode(StrEnum):
    RESEARCH_ONLY = "research_only"
    ASSISTED = "assisted"
    AUTONOMOUS = "autonomous"


class FactKind(StrEnum):
    CONTACT = "contact"
    SUMMARY = "summary"
    JOB = "job"
    BULLET = "bullet"
    SKILL = "skill"
    EDUCATION = "education"
    CERTIFICATION = "certification"
    PROJECT = "project"
    METRIC = "metric"
    LANGUAGE = "language"


class FactStatus(StrEnum):
    EXTRACTED = "extracted"  # parsed from the user's document, not yet reviewed
    VERIFIED = "verified"  # confirmed by the user; usable by generators
    REJECTED = "rejected"  # user marked as wrong; never used


class WorkMode(StrEnum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"


class EmploymentType(StrEnum):
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    TEMPORARY = "temporary"
    INTERNSHIP = "internship"


class DocumentStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    REJECTED = "rejected"


class JobStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"
    UNKNOWN = "unknown"


class UserJobStateValue(StrEnum):
    NEW = "new"
    SHORTLISTED = "shortlisted"
    DISMISSED = "dismissed"
    EXCLUDED = "excluded"


class MatchCategory(StrEnum):
    HIGH = "highly_relevant"
    MODERATE = "moderately_relevant"
    LOW = "low_relevance"
    REJECTED = "rejected"


class ApplicationStatus(StrEnum):
    DISCOVERED = "discovered"
    SHORTLISTED = "shortlisted"
    ANALYZED = "analyzed"
    MATERIALS_PREPARED = "materials_prepared"
    PENDING_APPROVAL = "pending_approval"
    READY_TO_SUBMIT = "ready_to_submit"
    SUBMITTING = "submitting"
    APPLIED = "applied"
    SUBMISSION_UNCERTAIN = "submission_uncertain"
    UNDER_REVIEW = "under_review"
    INTERVIEW = "interview"
    REJECTED = "rejected"
    OFFER = "offer"
    WITHDRAWN = "withdrawn"
    FAILED = "failed"
    CLOSED = "closed"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    WAITING_FOR_USER = "waiting_for_user"
