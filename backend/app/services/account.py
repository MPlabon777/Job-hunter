"""Account data export and deletion (the user's right to their data).

Export returns everything stored about the user in one JSON document, decrypted, except
secrets (password hash, refresh-token hashes) and embeddings.

Deletion removes the account and all of its rows. Application history and audit events are
append-only, so the transaction first sets app.purge_user to this user's id, which is the
only way their triggers allow a DELETE. Stored files (resumes, generated documents, form
screenshots) and the workflow checkpoints are removed after the database commit. One
anonymous audit event records that an account was deleted.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AuthError
from app.core.logging import get_logger
from app.core.security import verify_password
from app.db.base import Base
from app.db.models import (
    AgentRun,
    Application,
    ApplicationAnswer,
    ApplicationEvent,
    ApprovalRequest,
    AuditEvent,
    CoverLetter,
    Interview,
    InterviewPrep,
    JobAnalysis,
    JobMatch,
    Notification,
    ProfileFact,
    Resume,
    ResumeVersion,
    User,
    UserJobState,
    UserPreferences,
    UserProfile,
    UserVerifiedAnswer,
    UserWatchlist,
)
from app.services.storage import Storage

log = get_logger(__name__)
SKIP_COLUMNS = {"password_hash", "token_hash", "embedding", "locked_by", "locked_until",
                "push_token"}
EXPORT_TABLES: list[tuple[str, type[Base]]] = [
    ("profile_facts", ProfileFact), ("verified_answers", UserVerifiedAnswer),
    ("resumes", Resume), ("resume_versions", ResumeVersion), ("cover_letters", CoverLetter),
    ("watchlist", UserWatchlist), ("job_states", UserJobState), ("job_matches", JobMatch),
    ("job_analyses", JobAnalysis), ("applications", Application),
    ("application_events", ApplicationEvent), ("application_answers", ApplicationAnswer),
    ("approval_requests", ApprovalRequest), ("agent_runs", AgentRun),
    ("interviews", Interview), ("interview_preps", InterviewPrep),
    ("notifications", Notification), ("audit_events", AuditEvent),
]


def _row(obj: Any) -> dict[str, Any]:
    return {c.key: getattr(obj, c.key) for c in obj.__mapper__.column_attrs
            if c.key not in SKIP_COLUMNS}


async def export_account(session: AsyncSession, user: User) -> dict[str, Any]:
    profile = await session.get(UserProfile, user.id)
    prefs = await session.get(UserPreferences, user.id)
    data: dict[str, Any] = {
        "exported_at": datetime.now(UTC),
        "account": _row(user),
        "profile": _row(profile) if profile else None,
        "preferences": _row(prefs) if prefs else None,
    }
    for name, model in EXPORT_TABLES:
        column = model.user_id  # type: ignore[attr-defined]
        rows = await session.scalars(select(model).where(column == user.id))
        data[name] = [_row(r) for r in rows]
    return jsonable_encoder(data)  # type: ignore[no-any-return]


async def delete_account(session: AsyncSession, user: User, password: str,
                         storage: Storage) -> list[uuid.UUID]:
    """Delete the account. Returns the application IDs (for checkpoint cleanup)."""
    if not verify_password(user.password_hash, password):
        raise AuthError("Password is incorrect")
    uid = user.id
    keys: list[str] = []
    keys += [k for k in await session.scalars(select(Resume.storage_key)
                                              .where(Resume.user_id == uid)) if k]
    keys += [k for k in await session.scalars(select(ResumeVersion.storage_key)
                                              .where(ResumeVersion.user_id == uid)) if k]
    keys += [k for k in await session.scalars(select(CoverLetter.storage_key)
                                              .where(CoverLetter.user_id == uid)) if k]
    for snap in await session.scalars(select(ApprovalRequest.payload_snapshot)
                                      .where(ApprovalRequest.user_id == uid)):
        if isinstance(snap, dict) and snap.get("screenshot_key"):
            keys.append(str(snap["screenshot_key"]))
    app_ids = list(await session.scalars(select(Application.id)
                                         .where(Application.user_id == uid)))

    await session.execute(text("SELECT set_config('app.purge_user', :uid, true)"),
                          {"uid": str(uid)})
    # Applications first: they reference document versions with ON DELETE RESTRICT.
    await session.execute(delete(Application).where(Application.user_id == uid))
    await session.execute(delete(AuditEvent).where(AuditEvent.user_id == uid))
    await session.execute(delete(User).where(User.id == uid))
    session.add(AuditEvent(user_id=None, actor="system", action="account.deleted",
                           details={"applications": len(app_ids), "files": len(keys)}))
    await session.commit()

    for key in keys:
        try:
            await storage.delete(key)
        except Exception as exc:  # a missing file must not undo the deletion
            log.warning("account.file_delete_failed", error=type(exc).__name__)
    log.info("account.deleted", applications=len(app_ids), files=len(keys))
    return app_ids
