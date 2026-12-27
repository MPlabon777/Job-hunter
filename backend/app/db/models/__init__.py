"""Import every model so Base.metadata is complete (Alembic and tests rely on this)."""

from app.db.models.applications import (
    Application,
    ApplicationAnswer,
    ApplicationEvent,
    ApprovalRequest,
)
from app.db.models.documents import CoverLetter, Resume, ResumeVersion
from app.db.models.interviews import Interview, InterviewPrep
from app.db.models.jobs import (
    Company,
    JobAnalysis,
    JobMatch,
    JobPosting,
    JobSource,
    UserJobState,
    UserWatchlist,
)
from app.db.models.system import AgentLog, AgentRun, AgentTask, AuditEvent, Notification
from app.db.models.users import (
    ProfileFact,
    RefreshToken,
    User,
    UserPreferences,
    UserProfile,
    UserVerifiedAnswer,
)

__all__ = [
    "AgentLog", "AgentRun", "AgentTask", "Application", "ApplicationAnswer", "ApplicationEvent",
    "ApprovalRequest", "AuditEvent", "Company", "CoverLetter", "Interview",
    "InterviewPrep", "JobAnalysis", "JobMatch",
    "JobPosting", "JobSource", "Notification", "ProfileFact", "RefreshToken", "Resume",
    "ResumeVersion", "User", "UserJobState", "UserPreferences", "UserProfile",
    "UserVerifiedAnswer", "UserWatchlist",
]

# Tables that hold one user's data. Row-level security is enabled on each of them.
USER_SCOPED_TABLES = [
    "user_profiles", "profile_facts", "user_preferences", "user_verified_answers", "resumes",
    "resume_versions", "cover_letters", "user_job_states", "job_matches", "job_analyses",
    "applications", "application_events", "application_answers", "approval_requests",
    "agent_tasks", "agent_runs", "agent_logs", "notifications", "user_watchlist",
    "interviews", "interview_preps",
]
