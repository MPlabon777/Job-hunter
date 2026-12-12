from typing import Any

from fastapi import APIRouter

from app.api.deps import CurrentUser, SessionDep
from app.services.health import system_health

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/health", response_model=dict[str, Any])
async def health(user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    """Database, Redis and worker status, plus this user's agent run statistics."""
    return await system_health(session, user.id)
