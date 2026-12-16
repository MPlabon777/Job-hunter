import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Request

from app.agents.orchestrator import auto_prepare
from app.api.deps import CurrentUser, SessionDep, client_ip
from app.core.config import get_settings
from app.core.errors import AuthError, NotFoundError
from app.core.security import verify_password
from app.db.enums import AutomationMode
from app.db.models import UserPreferences
from app.schemas.profile import (
    AutomationState,
    AutomationUpdate,
    PreferencesOut,
    PreferencesUpdate,
)
from app.services import audit

router = APIRouter(tags=["preferences"])


async def _prefs(session: SessionDep, user_id: uuid.UUID) -> UserPreferences:
    prefs = await session.get(UserPreferences, user_id)
    if prefs is None:
        raise NotFoundError("Preferences not found")
    return prefs


def _state(p: UserPreferences) -> AutomationState:
    return AutomationState(
        automation_mode=p.automation_mode,
        automation_paused=p.automation_paused,
        daily_application_limit=p.daily_application_limit,
        total_application_limit=p.total_application_limit,
        auto_prepare_applications=p.auto_prepare_applications,
        auto_approve_documents=p.auto_approve_documents,
        max_auto_prepare_per_run=p.max_auto_prepare_per_run,
    )


async def _full_state(session: SessionDep, p: UserPreferences) -> AutomationState:
    """The settings plus what the server allows and what today has used, so the dashboard
    shows facts instead of fixed text."""
    state = _state(p)
    state.live_submission_enabled = get_settings().live_submission_enabled
    state.used_today = await auto_prepare.used_today(session, datetime.now(UTC))
    return state


@router.get("/preferences", response_model=PreferencesOut)
async def get_preferences(user: CurrentUser, session: SessionDep) -> PreferencesOut:
    return PreferencesOut.model_validate(await _prefs(session, user.id))


@router.put("/preferences", response_model=PreferencesOut)
async def update_preferences(
    body: PreferencesUpdate, user: CurrentUser, session: SessionDep
) -> PreferencesOut:
    prefs = await _prefs(session, user.id)
    changes = body.model_dump(exclude_unset=True, mode="json")
    for field, value in changes.items():
        setattr(prefs, field, value)
    await audit.record(session, action="preferences.update", user_id=user.id,
                       details={"fields": sorted(changes)})
    await session.commit()
    await session.refresh(prefs)
    return PreferencesOut.model_validate(prefs)


@router.get("/automation", response_model=AutomationState)
async def get_automation(user: CurrentUser, session: SessionDep) -> AutomationState:
    return await _full_state(session, await _prefs(session, user.id))


@router.put("/automation", response_model=AutomationState)
async def update_automation(
    body: AutomationUpdate, request: Request, user: CurrentUser, session: SessionDep
) -> AutomationState:
    prefs = await _prefs(session, user.id)
    before = _state(prefs).model_dump(mode="json")
    # Expanding what agents may do on their own needs the password again.
    expands = (
        (body.automation_mode == AutomationMode.AUTONOMOUS
         and prefs.automation_mode != AutomationMode.AUTONOMOUS)
        or (body.auto_approve_documents is True and not prefs.auto_approve_documents)
    )
    if expands and (
        not body.current_password or not verify_password(user.password_hash, body.current_password)
    ):
        await audit.record(session, action="automation.autonomous_denied", user_id=user.id,
                           ip=client_ip(request))
        await session.commit()
        raise AuthError("Enabling autonomous mode or automatic document approval requires "
                        "your current password")
    for field in ("automation_mode", "daily_application_limit", "total_application_limit",
                  "auto_prepare_applications", "auto_approve_documents",
                  "max_auto_prepare_per_run"):
        value = getattr(body, field)
        if field in body.model_fields_set:
            if value is not None or field == "total_application_limit":
                setattr(prefs, field, value)
    if prefs.automation_mode != AutomationMode.AUTONOMOUS:
        prefs.auto_approve_documents = False  # only meaningful in autonomous mode
    await audit.record(session, action="automation.update", user_id=user.id,
                       ip=client_ip(request),
                       details={"before": before, "after": _state(prefs).model_dump(mode="json")})
    await session.commit()
    return await _full_state(session, prefs)


@router.post("/automation/pause", response_model=AutomationState)
async def pause(request: Request, user: CurrentUser, session: SessionDep) -> AutomationState:
    """Global pause. Agents check this flag before every step (Phase 7)."""
    prefs = await _prefs(session, user.id)
    prefs.automation_paused = True
    await audit.record(session, action="automation.pause", user_id=user.id, ip=client_ip(request))
    await session.commit()
    return await _full_state(session, prefs)


@router.post("/automation/resume", response_model=AutomationState)
async def resume(request: Request, user: CurrentUser, session: SessionDep) -> AutomationState:
    prefs = await _prefs(session, user.id)
    prefs.automation_paused = False
    await audit.record(session, action="automation.resume", user_id=user.id, ip=client_ip(request))
    await session.commit()
    return await _full_state(session, prefs)
