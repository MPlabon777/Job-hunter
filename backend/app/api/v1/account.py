from typing import Any

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.agents.orchestrator.checkpoint import checkpointer
from app.agents.orchestrator.graph import thread_id
from app.api.deps import CurrentUser, SessionDep, StorageDep, client_ip
from app.core.errors import ValidationFailed
from app.core.logging import get_logger
from app.services import account as account_service
from app.services import audit

router = APIRouter(prefix="/account", tags=["account"])
log = get_logger(__name__)


class DeleteAccount(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    confirm: str = Field(description='Must be exactly "DELETE"')


@router.get("/export")
async def export_account(request: Request, user: CurrentUser,
                         session: SessionDep) -> JSONResponse:
    """Download everything stored about you as JSON (decrypted; secrets excluded)."""
    data: dict[str, Any] = await account_service.export_account(session, user)
    await audit.record(session, action="account.exported", user_id=user.id,
                       ip=client_ip(request))
    await session.commit()
    return JSONResponse(data, headers={
        "Content-Disposition": 'attachment; filename="job-hunter-export.json"',
        "Cache-Control": "no-store"})


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(body: DeleteAccount, response: Response, user: CurrentUser,
                         session: SessionDep, storage: StorageDep) -> None:
    """Permanently delete the account, its documents, applications and history."""
    if body.confirm != "DELETE":
        raise ValidationFailed('Type "DELETE" to confirm')
    app_ids = await account_service.delete_account(session, user, body.current_password,
                                                   storage)
    try:
        async with checkpointer() as saver:
            for app_id in app_ids:
                await saver.adelete_thread(thread_id(app_id))
    except Exception as exc:  # checkpoints hold only IDs; the account is already gone
        log.warning("account.checkpoint_cleanup_failed", error=type(exc).__name__)
    response.delete_cookie("jh_refresh", path="/api/v1/auth")
