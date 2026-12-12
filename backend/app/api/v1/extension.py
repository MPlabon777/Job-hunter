"""Endpoints for the Job-Hunter browser extension.

The extension fills application forms in the user's own browser and attaches tailored
documents. It never submits: the user reviews the page and clicks the employer's button.
Every call is scoped to the signed-in user, like the rest of the API.
"""

import uuid
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, status

from app.api.deps import CurrentUser, LLMDep, SessionDep, StorageDep, client_ip
from app.core.errors import AuthError
from app.core.ratelimit import TooManyAttempts, get_login_limiter
from app.db.enums import ApplicationStatus
from app.db.session import set_session_user
from app.schemas.extension import (
    ExtensionLogin,
    ExtensionRefresh,
    ExtensionTokens,
    FillPlanIn,
    FillPlanOut,
    MarkAppliedIn,
    MarkAppliedOut,
    MaterialsIn,
    MaterialsOut,
    PageJob,
    ResolvedJob,
)
from app.services import audit
from app.services import auth as auth_service
from app.services import extension as ext

router = APIRouter(prefix="/extension", tags=["browser extension"])


# ---- sign-in ------------------------------------------------------------------------------

@router.post("/auth/login", response_model=ExtensionTokens)
async def login(body: ExtensionLogin, request: Request, session: SessionDep) -> ExtensionTokens:
    ip = client_ip(request)
    limiter = get_login_limiter()
    try:
        await limiter.check(body.email, ip)
    except TooManyAttempts:
        await audit.record(session, action="auth.login_throttled", user_id=None, ip=ip)
        await session.commit()
        raise
    try:
        user = await auth_service.authenticate(session, body.email, body.password, ip)
    except AuthError:
        await session.commit()  # keep the failed-login audit record
        await limiter.failed(body.email, ip)
        raise
    await limiter.succeeded(body.email, ip)
    access, ttl, raw, _ = await auth_service.issue_tokens(session, user.id)
    await audit.record(session, action="extension.login", user_id=user.id, ip=ip)
    await session.commit()
    return ExtensionTokens(access_token=access, refresh_token=raw, expires_in=ttl)


@router.post("/auth/refresh", response_model=ExtensionTokens)
async def refresh(body: ExtensionRefresh, session: SessionDep) -> ExtensionTokens:
    _, access, ttl, new_raw = await auth_service.rotate_refresh(session, body.refresh_token)
    await session.commit()
    return ExtensionTokens(access_token=access, refresh_token=new_raw, expires_in=ttl)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(body: ExtensionRefresh, request: Request, session: SessionDep) -> None:
    user_id = await auth_service.revoke_refresh(session, body.refresh_token)
    if user_id:
        await set_session_user(session, user_id)
        await audit.record(session, action="extension.logout", user_id=user_id,
                           ip=client_ip(request))
    await session.commit()


# ---- jobs and materials -------------------------------------------------------------------

@router.post("/jobs/resolve", response_model=ResolvedJob)
async def resolve_job(body: PageJob, user: CurrentUser, session: SessionDep) -> ResolvedJob:
    """Find the job behind the page the user is on, or add it from what the page shows."""
    out = await ext.resolve_job(session, user.id, body)
    if out.created:
        await audit.record(session, action="extension.job_added", user_id=user.id,
                           target_type="job", target_id=out.job_id,
                           details={"host": urlsplit(str(body.page_url)).hostname})
    await session.commit()
    return out


@router.post("/jobs/{job_id}/materials", response_model=MaterialsOut)
async def materials(job_id: uuid.UUID, body: MaterialsIn, user: CurrentUser,
                    session: SessionDep, llm: LLMDep, storage: StorageDep) -> MaterialsOut:
    """The job's tailored resume and cover letter: reused when they exist, else generated
    from verified facts only. New documents are drafts until the user approves them."""
    await ext.ensure_allowed(session, user.id, body.trigger)
    out = await ext.materials(session, user.id, job_id, use_llm=body.use_llm,
                              regenerate=body.regenerate, llm=llm, storage=storage)
    await audit.record(session, action="extension.materials", user_id=user.id,
                       target_type="job", target_id=job_id,
                       details={"trigger": body.trigger,
                                "generated": [d.kind for d in (out.resume, out.cover_letter)
                                              if d is not None and not d.reused]})
    await session.commit()
    return out


@router.post("/fill-plan", response_model=FillPlanOut)
async def fill_plan(body: FillPlanIn, user: CurrentUser, session: SessionDep) -> FillPlanOut:
    """Values for the form on the page, from verified information only. Questions without a
    confirmed answer, and sensitive ones the user has not marked reusable, come back as
    escalations for the user to answer on the page."""
    await ext.ensure_allowed(session, user.id, body.trigger)
    out = await ext.fill_plan(session, user.id, body)
    # Field labels and counts only: the values are the user's personal information.
    await audit.record(session, action="extension.fill_plan", user_id=user.id,
                       target_type="job" if body.job_id else None, target_id=body.job_id,
                       details={"host": urlsplit(str(body.page_url)).hostname,
                                "trigger": body.trigger, "filled": len(out.values),
                                "files": len(out.files), "escalated": len(out.escalations)})
    await session.commit()
    return out


@router.post("/jobs/{job_id}/applied", response_model=MarkAppliedOut)
async def mark_applied(job_id: uuid.UUID, body: MarkAppliedIn, user: CurrentUser,
                       session: SessionDep) -> MarkAppliedOut:
    """The user submitted the form themselves; record it so tracking and duplicate checks
    know about it."""
    app = await ext.mark_applied(
        session, user.id, job_id, resume_version_id=body.resume_version_id,
        cover_letter_id=body.cover_letter_id,
        page_url=str(body.page_url) if body.page_url else None, note=body.note)
    await audit.record(session, action="application.status_set", user_id=user.id,
                       target_type="application", target_id=app.id,
                       details={"status": ApplicationStatus.APPLIED, "via": ext.SOURCE_KIND})
    await session.commit()
    await session.refresh(app)
    return MarkAppliedOut(application_id=app.id, status=ApplicationStatus(app.status),
                          submitted_at=app.submitted_at)
